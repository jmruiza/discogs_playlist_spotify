#!/usr/bin/env python3
"""
Spotify Best Tracks (sin audio features) desde tu CSV de vinilos
----------------------------------------------------------------
- Selecciona 1 track por álbum usando SOLO endpoints aún disponibles:
  * Get Album's Tracks (/albums/{id}/tracks)  -> IDs
  * Get Several Tracks (/tracks?ids=...)      -> popularity, duration_ms, etc.
  * Fallback: Get Artist's Top Tracks         -> elegir el primero que pertenezca al álbum

- Ordena la playlist para un flujo agradable usando popularidad y duración
  (warm-up -> peak -> cooldown) SIN audio features.

Requisitos:
  pip install spotipy pandas python-dotenv

Variables de entorno (.env):
  SPOTIPY_CLIENT_ID=...
  SPOTIPY_CLIENT_SECRET=...
  SPOTIPY_REDIRECT_URI=http://localhost:9090/callback
"""
import argparse
import os
import logging
import datetime as dt
from typing import List, Dict, Optional, Tuple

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
        raise ValueError(f"CSV debe tener columnas '{artist_col}' y '{title_col}'. Tiene: {list(df.columns)}")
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
                                      description="Mejores tracks por álbum (sin audio features)")
    logging.info(f"Creada playlist: {name}")
    return created["id"]


def search_album(sp: spotipy.Spotify, artist: str, title: str, market: str = "from_token") -> Optional[Dict]:
    # Búsqueda estricta
    q = f'album:"{title}" artist:"{artist}"'
    res = sp.search(q=q, type="album", limit=3, market=market)
    items = res.get("albums", {}).get("items", [])
    if items:
        return items[0]
    # Búsqueda relajada
    q = f'{title} {artist}'
    res = sp.search(q=q, type="album", limit=5, market=market)
    items = res.get("albums", {}).get("items", [])
    if items:
        return items[0]
    return None


def album_best_track_by_popularity(sp: spotipy.Spotify, album_id: str, market: str = "from_token") -> Optional[Dict]:
    tracks_paged = sp.album_tracks(album_id, limit=50, market=market)
    items = tracks_paged.get("items", [])
    if not items:
        return None
    ids = [t["id"] for t in items if t.get("id")]
    if not ids:
        return None
    # Popularidad por cada track
    # /tracks permite hasta 50 IDs por petición
    detail = sp.tracks(ids)
    tlist = detail.get("tracks", [])
    # Filtrar nulos y elegir mayor popularity (si popularity==0, usar track_number como desempate)
    ranked = []
    for t in tlist:
        if not t:
            continue
        ranked.append({
            "uri": t["uri"],
            "id": t["id"],
            "name": t["name"],
            "popularity": t.get("popularity", 0),
            "duration_ms": t.get("duration_ms", 0),
            "explicit": t.get("explicit", False),
            "track_number": t.get("track_number", 0),
            "disc_number": t.get("disc_number", 1),
            "album_id": album_id
        })
    if not ranked:
        return None
    ranked.sort(key=lambda x: (x["popularity"], -x["explicit"], -x["track_number"]), reverse=True)
    return ranked[0]


def fallback_artist_top_track_in_album(sp: spotipy.Spotify, artist_id: str, album_id: str, market: str = "from_token") -> Optional[Dict]:
    # Busca top tracks del artista y elige la primera que pertenezca a ese álbum
    tops = sp.artist_top_tracks(artist_id, market=market).get("tracks", [])
    for t in tops:
        alb = t.get("album") or {}
        if alb.get("id") == album_id:
            return {
                "uri": t["uri"],
                "id": t["id"],
                "name": t["name"],
                "popularity": t.get("popularity", 0),
                "duration_ms": t.get("duration_ms", 0),
                "explicit": t.get("explicit", False),
                "track_number": t.get("track_number", 0),
                "disc_number": t.get("disc_number", 1),
                "album_id": album_id
            }
    return None


def compute_flow_order(tracks: List[Dict]) -> List[Dict]:
    """Ordena para flujo usando popularidad y duración (sin audio features).
       - Warm-up: tercil inferior de popularidad (duraciones cortas primero)
       - Peak: tercil superior (popularidad descendente)
       - Cooldown: tercil medio (duraciones largas primero)
    """
    import pandas as pd
    df = pd.DataFrame(tracks)
    df["popularity"] = df["popularity"].fillna(df["popularity"].mean() if len(df) else 0)
    df["duration_ms"] = df["duration_ms"].fillna(df["duration_ms"].median() if len(df) else 0)

    p = df["popularity"]
    q1, q2 = p.quantile(1/3), p.quantile(2/3)
    warm = df[p <= q1].copy().sort_values(by=["duration_ms"], ascending=True)
    peak = df[p > q2].copy().sort_values(by=["popularity", "duration_ms"], ascending=[False, True])
    cool = df[(p > q1) & (p <= q2)].copy().sort_values(by=["duration_ms"], ascending=False)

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
                   playlist_name: Optional[str],
                   public: bool,
                   artist_col: str,
                   title_col: str,
                   market: str,
                   verbose: bool):
    setup_logging(verbose)
    sp = spotify_client()
    df = read_collection(csv_path, artist_col, title_col)
    if not playlist_name:
        playlist_name = f"Best Tracks (popularity) – {dt.date.today().isoformat()}"
    playlist_id = ensure_playlist(sp, playlist_name, public)

    selected, misses = [], []

    for _, row in df.iterrows():
        artist, title = str(row["Artist"]).strip(), str(row["Title"]).strip()
        album = search_album(sp, artist, title, market=market)
        if not album:
            misses.append({"Artist": artist, "Title": title, "reason": "album_not_found"})
            continue
        best = album_best_track_by_popularity(sp, album["id"], market=market)
        if not best:
            # fallback: top tracks del artista que pertenezcan al álbum
            artists = album.get("artists", [])
            artist_id = artists[0]["id"] if artists else None
            if artist_id:
                best = fallback_artist_top_track_in_album(sp, artist_id, album["id"], market=market)
        if not best:
            misses.append({"Artist": artist, "Title": title, "reason": "no_track_selected"})
            continue

        best["artist"] = artist
        best["album"] = title
        selected.append(best)

    if not selected:
        logging.warning("No se seleccionaron tracks. Revisa el CSV o las credenciales.")
        print("No se pudo generar la playlist.")
        return

    # Orden con flujo
    ordered = compute_flow_order(selected)

    # Evitar duplicados exactos por URI
    uris, seen = [], set()
    for t in ordered:
        u = t["uri"]
        if u and u not in seen:
            seen.add(u)
            uris.append(u)

    # Añadir a playlist
    for batch in chunked(uris, 100):
        sp.playlist_add_items(playlist_id, batch)

    # Reporte
    out_path = os.path.splitext(csv_path)[0] + "_best_tracks_popularity_report.csv"
    pd.DataFrame(ordered).to_csv(out_path, index=False)

    print(f"✅ Playlist creada/actualizada: {playlist_name}")
    print(f"   Canciones añadidas: {len(uris)}  |  No seleccionadas: {len(misses)}")
    print(f"   Reporte: {out_path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Crea una playlist con el mejor track por álbum usando popularidad (sin audio features)")
    ap.add_argument("--csv", required=True, help="Ruta al CSV (export Discogs)")
    ap.add_argument("--playlist-name", default=None, help="Nombre de la playlist destino")
    ap.add_argument("--public", default="false", choices=["true", "false"], help="Playlist pública?")
    ap.add_argument("--artist-col", default="Artist", help="Columna Artista en el CSV")
    ap.add_argument("--title-col", default="Title", help="Columna Álbum/Título en el CSV")
    ap.add_argument("--market", default="from_token", help="Código de mercado (e.g., MX, US) o 'from_token'")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    build_playlist(
        csv_path=args.csv,
        playlist_name=args.playlist_name,
        public=(args.public.lower() == "true"),
        artist_col=args.artist_col,
        title_col=args.title_col,
        market=args.market,
        verbose=args.verbose
    )
