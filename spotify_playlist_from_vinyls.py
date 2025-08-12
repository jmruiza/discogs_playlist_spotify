#!/usr/bin/env python3
"""
Spotify Playlist Generator from Vinyl Collection CSV
----------------------------------------------------
Creates a Spotify playlist from a Discogs-style CSV export like:
Columns used: Artist, Title, Released (optional)

Strategy
- Treat each row as an ALBUM (vinilo LP). We'll try to find the album on Spotify and add its first track
  (or most popular track if the album isn't found).
- Fallbacks: if album search fails, try to find a track by Title + Artist.
- Skips duplicates and logs misses.

Prereqs
1) pip install spotipy pandas python-dotenv
2) Create a Spotify app: https://developer.spotify.com/dashboard
3) Set env vars (recommended via .env in the same folder as this script):
   SPOTIPY_CLIENT_ID=...
   SPOTIPY_CLIENT_SECRET=...
   SPOTIPY_REDIRECT_URI=http://localhost:9090/callback
4) First run will open a browser to authorize. Scopes: playlist-modify-private, playlist-modify-public

Usage
- Place your CSV somewhere (e.g., ./jmruizab-collection.csv)
- Run:
    python spotify_playlist_from_vinyls.py --csv ./jmruizab-collection.csv \
        --playlist-name "Mi colección en Spotify" \
        --public false \
        --tracks-per-album 1

Tips
- If your CSV has different column names, use --artist-col and --title-col to map them.
"""
import argparse
import datetime as dt
import logging
import os
import sys
from typing import Optional, Tuple, List, Dict

import pandas as pd
from dotenv import load_dotenv
import spotipy
from spotipy.oauth2 import SpotifyOAuth

# ---------------------
# Helpers
# ---------------------
def setup_logging(verbose: bool):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format='[%(levelname)s] %(message)s'
    )

def read_collection(csv_path: str, artist_col: str, title_col: str) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    # Normalize columns
    if artist_col not in df.columns:
        raise ValueError(f"Artist column '{artist_col}' not found in CSV. Available: {list(df.columns)}")
    if title_col not in df.columns:
        raise ValueError(f"Title column '{title_col}' not found in CSV. Available: {list(df.columns)}")
    df = df[[artist_col, title_col]].rename(columns={artist_col: "Artist", title_col: "Title"})
    # Drop missing/duplicates
    df = df.dropna(subset=["Artist", "Title"]).drop_duplicates()
    return df

def spotify_client(scopes: List[str]) -> spotipy.Spotify:
    load_dotenv()  # loads SPOTIPY_* vars if .env is present
    client = spotipy.Spotify(auth_manager=SpotifyOAuth(scope=" ".join(scopes)))
    return client

def ensure_user_and_playlist(sp: spotipy.Spotify, name: str, public: bool) -> Tuple[str, str]:
    me = sp.me()
    user_id = me["id"]
    # Try to find an existing playlist with same name to avoid duplicates
    playlist_id = None
    results = sp.current_user_playlists(limit=50)
    while results:
        for pl in results["items"]:
            if pl["name"] == name:
                playlist_id = pl["id"]
                logging.info(f"Using existing playlist: {name} ({playlist_id})")
                return user_id, playlist_id
        if results["next"]:
            results = sp.next(results)
        else:
            results = None
    # Create new
    created = sp.user_playlist_create(user=user_id, name=name, public=public, description="Generado desde mi colección de vinilos")
    playlist_id = created["id"]
    logging.info(f"Created playlist: {name} ({playlist_id})")
    return user_id, playlist_id

def pick_album_track(sp: spotipy.Spotify, album_id: str, pick_first: bool = True) -> Optional[str]:
    tracks = sp.album_tracks(album_id=album_id, limit=50)
    if not tracks or len(tracks.get("items", [])) == 0:
        return None
    if pick_first:
        return tracks["items"][0]["uri"]
    # otherwise pick the shortest to keep flow tight
    items = tracks["items"]
    items_sorted = sorted(items, key=lambda t: t.get("duration_ms", 99999999))
    return items_sorted[0]["uri"]

def search_best_album(sp: spotipy.Spotify, artist: str, title: str) -> Optional[str]:
    # Prefer exact album matches
    query = f'album:"{title}" artist:"{artist}"'
    res = sp.search(q=query, type="album", limit=3)
    items = res.get("albums", {}).get("items", [])
    if items:
        return items[0]["id"]
    # Relaxed search
    query = f'{title} {artist}'
    res = sp.search(q=query, type="album", limit=3)
    items = res.get("albums", {}).get("items", [])
    if items:
        return items[0]["id"]
    return None

def search_best_track(sp: spotipy.Spotify, artist: str, title: str) -> Optional[str]:
    query = f'track:"{title}" artist:"{artist}"'
    res = sp.search(q=query, type="track", limit=5)
    items = res.get("tracks", {}).get("items", [])
    if items:
        return items[0]["uri"]
    # Relaxed fallback
    query = f'{title} {artist}'
    res = sp.search(q=query, type="track", limit=5)
    items = res.get("tracks", {}).get("items", [])
    if items:
        return items[0]["uri"]
    return None

def chunked(iterable, size: int):
    chunk = []
    for x in iterable:
        chunk.append(x)
        if len(chunk) == size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk

# ---------------------
# Main logic
# ---------------------
def build_playlist(
    csv_path: str,
    playlist_name: Optional[str] = None,
    public: bool = False,
    tracks_per_album: int = 1,
    artist_col: str = "Artist",
    title_col: str = "Title",
    verbose: bool = False,
):
    setup_logging(verbose)
    scopes = ["playlist-modify-private", "playlist-modify-public", "user-library-read"]
    sp = spotify_client(scopes)

    df = read_collection(csv_path, artist_col, title_col)
    if not playlist_name:
        today = dt.date.today().isoformat()
        playlist_name = f"Vinilos – {today}"

    _, playlist_id = ensure_user_and_playlist(sp, playlist_name, public)

    added_uris = []
    misses: List[Dict[str, str]] = []

    for _, row in df.iterrows():
        artist = str(row["Artist"]).strip()
        title  = str(row["Title"]).strip()

        # Try album-first strategy
        uri_candidates: List[str] = []
        album_id = search_best_album(sp, artist, title)
        if album_id:
            # add N tracks from album (first N)
            tracks = sp.album_tracks(album_id=album_id, limit=50).get("items", [])
            for i, t in enumerate(tracks[:max(1, tracks_per_album)]):
                uri_candidates.append(t["uri"])

        # Fallback: a single track by title+artist
        if not uri_candidates:
            t_uri = search_best_track(sp, artist, title)
            if t_uri:
                uri_candidates.append(t_uri)

        if uri_candidates:
            # avoid duplicates
            for uri in uri_candidates:
                if uri not in added_uris:
                    added_uris.append(uri)
        else:
            misses.append({"Artist": artist, "Title": title})

    # Push to Spotify in batches of 100
    for batch in chunked(added_uris, 100):
        sp.playlist_add_items(playlist_id, batch)

    # Save a small report
    report_path = os.path.splitext(csv_path)[0] + "_spotify_report.csv"
    report_rows = [{"status": "added", "uri": u} for u in added_uris] + \
                  [{"status": "miss", "Artist": m["Artist"], "Title": m["Title"]} for m in misses]
    pd.DataFrame(report_rows).to_csv(report_path, index=False)

    logging.info(f"Added {len(added_uris)} tracks. Misses: {len(misses)}.")
    logging.info(f"Report saved to: {report_path}")
    print(f"\n✅ Playlist ready: {playlist_name}")
    print(f"   Tracks added: {len(added_uris)}  |  Misses: {len(misses)}")
    print(f"   Report: {report_path}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create a Spotify playlist from a Discogs-style CSV")
    parser.add_argument("--csv", required=True, help="Path to CSV (Discogs export)")
    parser.add_argument("--playlist-name", default=None, help="Name of the playlist to create/use")
    parser.add_argument("--public", default="false", choices=["true", "false"], help="Make the playlist public?")
    parser.add_argument("--tracks-per-album", type=int, default=1, help="How many tracks to take from each album")
    parser.add_argument("--artist-col", default="Artist", help="CSV column for artist")
    parser.add_argument("--title-col", default="Title", help="CSV column for album/track title")
    parser.add_argument("--verbose", action="store_true", help="Verbose logging")
    args = parser.parse_args()

    build_playlist(
        csv_path=args.csv,
        playlist_name=args.playlist_name,
        public=(args.public.lower() == "true"),
        tracks_per_album=max(1, args.tracks_per_album),
        artist_col=args.artist_col,
        title_col=args.title_col,
        verbose=args.verbose,
    )
