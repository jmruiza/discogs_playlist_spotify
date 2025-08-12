#!/usr/bin/env python3
"""
Spotify Best-Track Flow Playlist from Vinyl Collection
------------------------------------------------------
- Para cada álbum del CSV, elige la "mejor" canción usando una mezcla de:
  * Popularidad del track en Spotify
  * Danceability, Energy, Valence (audio features)
- Luego ordena todas las canciones para mantener un flujo agradable:
  warm-up (baja->media) -> peak (alta) -> cooldown (media)

Requisitos:
  pip install spotipy pandas python-dotenv numpy

Variables de entorno (.env):
  SPOTIPY_CLIENT_ID=...
  SPOTIPY_CLIENT_SECRET=...
  SPOTIPY_REDIRECT_URI=http://localhost:9090/callback
"""
import argparse
import os
import logging
import datetime as dt
from typing import List, Dict, Optional

import numpy as np
import pandas as pd
from dotenv import load_dotenv
import spotipy
from spotipy.oauth2 import SpotifyOAuth


def setup_logging(verbose: bool):
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format='[%(levelname)s] %(message)s')


def read_collection(csv_path: str, artist_col: str, title_col: str) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    if artist_col not in df.columns or title_col not in df.columns:
        raise ValueError(f"CSV debe contener columnas '{artist_col}' y '{title_col}'. Tiene: {list(df.columns)}")
    df = df[[artist_col, title_col]].rename(columns={artist_col: "Artist", title_col: "Title"})
    df = df.dropna().drop_duplicates()
    return df


def spotify_client() -> spotipy.Spotify:
    load_dotenv()
    scope = "playlist-modify-private playlist-modify-public user-library-read"
    return spotipy.Spotify(auth_manager=SpotifyOAuth(scope=scope))


def ensure_playlist(sp: spotipy.Spotify, name: str, public: bool) -> str:
    me = sp.me()
    user_id = me["id"]
    results = sp.current_user_playlists(limit=50)
    while results:
        for pl in results["items"]:
            if pl["name"] == name:
                logging.info(f"Usando playlist existente: {name}")
                return pl["id"]
        results = sp.next(results) if results["next"] else None
    created = sp.user_playlist_create(user=user_id, name=name, public=public,
                                      description="Mejores tracks (flujo) generado desde colección de vinilos")
    logging.info(f"Creada playlist: {name}")
    return created["id"]


def search_album(sp: spotipy.Spotify, artist: str, title: str) -> Optional[str]:
    # Búsqueda estricta
    q = f'album:"{title}" artist:"{artist}"'
    res = sp.search(q=q, type="album", limit=3)
    items = res.get("albums", {}).get("items", [])
    if items:
        return items[0]["id"]
    # Búsqueda relajada
    q = f'{title} {artist}'
    res = sp.search(q=q, type="album", limit=3)
    items = res.get("albums", {}).get("items", [])
    if items:
        return items[0]["id"]
    return None


def best_track_from_album(sp: spotipy.Spotify, album_id: str) -> Optional[Dict]:
    tracks = sp.album_tracks(album_id, limit=50).get("items", [])
    if not tracks:
        return None
    # Obtener features en batch
    track_ids = [t["id"] for t in tracks if t.get("id")]
    features = []
    try:
        for batch in chunked(track_ids, 100):
            batch_features = sp.audio_features(batch)
            if batch_features:
                features.extend(batch_features)
    except Exception as e:
        logging.error(f"Error al obtener características de audio: {e}")
        features = []

    # Filtra los resultados nulos (por si algún ID no existe)
    features = [f for f in features if f is not None]

    feat_map = {f["id"]: f for f in features if f}
    # Popularidad
    track_objs = sp.tracks(track_ids).get("tracks", [])
    pop_map = {t["id"]: t.get("popularity", 0) for t in track_objs if t}

    scored = []
    for t in tracks:
        tid = t.get("id")
        if not tid:
            continue
        f = feat_map.get(tid)
        pop = pop_map.get(tid, 0)
        if not f:
            score = pop / 100.0
            tempo = energy = dance = valence = None
        else:
            pop_n = pop / 100.0
            energy = f.get("energy") or 0.0
            dance = f.get("danceability") or 0.0
            valence = f.get("valence") or 0.0
            tempo = f.get("tempo") or 0.0
            score = 0.55*pop_n + 0.25*dance + 0.15*energy + 0.05*valence

        scored.append({
            "uri": t["uri"],
            "name": t["name"],
            "popularity": pop,
            "score": score,
            "tempo": tempo,
            "energy": energy,
            "danceability": dance,
            "valence": valence
        })

    best = sorted(scored, key=lambda x: (x["score"], x["popularity"]), reverse=True)[0]
    return best


def compute_flow_order(tracks: List[Dict]) -> List[Dict]:
    """Ordena para flujo: warm-up -> peak -> cooldown."""
    df = pd.DataFrame(tracks)
    for col in ["energy", "tempo", "danceability", "valence", "popularity"]:
        if col in df.columns:
            df[col] = df[col].fillna(df[col].mean())

    e = df["energy"]
    q1, q2 = e.quantile(1/3), e.quantile(2/3)
    warm = df[e <= q1].copy().sort_values(by=["tempo", "danceability"], ascending=[True, True])
    peak = df[e > q2].copy().sort_values(by=["energy", "popularity", "tempo"], ascending=[False, False, True])
    cool = df[(e > q1) & (e <= q2)].copy().sort_values(by=["tempo", "valence"], ascending=[False, False])

    ordered = pd.concat([warm, peak, cool]).to_dict("records")
    return ordered


def chunked(xs, n):
    buf = []
    for x in xs:
        buf.append(x)
        if len(buf) == n:
            yield buf
            buf = []
    if buf:
        yield buf


def build_playlist(csv_path: str,
                   playlist_name: str,
                   public: bool,
                   artist_col: str,
                   title_col: str,
                   verbose: bool):
    setup_logging(verbose)
    sp = spotify_client()
    df = read_collection(csv_path, artist_col, title_col)
    if not playlist_name:
        playlist_name = f"Best Tracks Flow – {dt.date.today().isoformat()}"
    playlist_id = ensure_playlist(sp, playlist_name, public)

    selected, misses = [], []
    for _, row in df.iterrows():
        artist, title = str(row["Artist"]).strip(), str(row["Title"]).strip()
        album_id = search_album(sp, artist, title)
        if not album_id:
            misses.append({"Artist": artist, "Title": title, "reason": "album_not_found"})
            continue
        best = best_track_from_album(sp, album_id)
        if not best:
            misses.append({"Artist": artist, "Title": title, "reason": "no_tracks"})
            continue
        best["artist"] = artist
        best["album"] = title
        selected.append(best)

    if not selected:
        logging.warning("No se seleccionaron tracks. Revisa el CSV o las credenciales.")
        print("No se pudo generar la playlist.")
        return

    ordered = compute_flow_order(selected)

    seen = set()
    uris = []
    for t in ordered:
        if t["uri"] not in seen:
            seen.add(t["uri"])
            uris.append(t["uri"])

    for batch in chunked(uris, 100):
        spotipy.Spotify(auth_manager=SpotifyOAuth(scope="playlist-modify-private playlist-modify-public user-library-read")).playlist_add_items(playlist_id, batch)

    # Reporte
    report_path = os.path.splitext(csv_path)[0] + "_best_tracks_flow_report.csv"
    pd.DataFrame(ordered).to_csv(report_path, index=False)

    print(f"✅ Playlist creada/actualizada: {playlist_name}")
    print(f"   Canciones añadidas: {len(uris)}  |  No encontradas: {len(misses)}")
    print(f"   Reporte: {report_path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Crea una playlist con los mejores tracks por álbum y flujo musical")
    ap.add_argument("--csv", required=True, help="Ruta al CSV (export Discogs)")
    ap.add_argument("--playlist-name", default=None, help="Nombre de la playlist destino")
    ap.add_argument("--public", default="false", choices=["true", "false"], help="Playlist pública?")
    ap.add_argument("--artist-col", default="Artist", help="Columna Artista en el CSV")
    ap.add_argument("--title-col", default="Title", help="Columna Álbum/Título en el CSV")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    build_playlist(
        csv_path=args.csv,
        playlist_name=args.playlist_name,
        public=(args.public.lower() == "true"),
        artist_col=args.artist_col,
        title_col=args.title_col,
        verbose=args.verbose
    )
