
# Discogs Spotify: Create a Spotify Playlist from Vinyl Records

This project allows you to generate a Spotify playlist based on your vinyl collection registered in Discogs. The script extracts information from your vinyls and searches for the corresponding tracks on Spotify, automatically creating a playlist.

## Requirements

- Python 3.8 or higher
- Spotify account and API credentials
- Discogs account and API token

## Installation

1. Clone this repository:
   ```bash
   git clone https://github.com/your_user/discogs_spotify.git
   cd discogs_spotify
   ```
2. Create a virtual environment (optional but recommended):
   ```bash
   python3 -m venv env
   source env/bin/activate
   ```
3. Install the required dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Copy the example environment file and set your credentials:
   ```bash
   cp env.example .env
   # Edit .env with your Discogs and Spotify keys
   ```


## Quick Start

1. Create an app in the Spotify dashboard and obtain your `CLIENT_ID`, `CLIENT_SECRET`, and set a `REDIRECT_URI` (you can use the example one below).
2. Install dependencies:
   ```bash
   pip install spotipy pandas python-dotenv
   ```
3. Create a `.env` file next to the script (you can start from the provided template):
   ```ini
   SPOTIPY_CLIENT_ID=your_id
   SPOTIPY_CLIENT_SECRET=your_secret
   SPOTIPY_REDIRECT_URI=http://localhost:9090/callback
   ```
4. Run the script pointing to your CSV (your file should have columns `Artist` and `Title`):
   ```bash
   python spotify_playlist_from_vinyls.py \
     --csv ./your-collection.csv \
     --playlist-name "My Vinyls – auto" \
     --public false \
     --tracks-per-album 1
   ```

## How it works

- The script tries to locate each album (`Title` + `Artist`) on Spotify and adds the first track (or more if you increase `--tracks-per-album`).
- If the album is not found, it tries to search for a song with that `Title` and `Artist`.
- Avoids duplicates, creates (or reuses) the playlist, and generates a CSV report with what was added and what could not be found.

### Customization

You can adjust the script to, for example:
- Add the most popular tracks from each album
- Limit by decade (e.g., only 70s–80s)
- Build several themed playlists (rock, compilations, national, etc.)

## Project Structure

- `spotify_playlist_from_vinyls.py`: Main script to generate the playlist.
- `env.example`: Example environment variables file.
- `.gitignore`: Git exclusions.

## Notes

- Make sure your Discogs and Spotify API tokens are correctly set in the `.env` file.
- The script may require adjustments depending on your Discogs collection format.

## License

MIT
