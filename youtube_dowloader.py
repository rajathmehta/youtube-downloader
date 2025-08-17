import yt_dlp

# Get playlist URL from user
playlist_url = 'https://www.youtube.com/watch?v=LvySJGj-88U&list=PLoROMvodv4rPP6braWoRt5UCXYZ71GZIQ'#input("Enter YouTube playlist URL: ")

# Options for downloading videos
ydl_opts = {
    'outtmpl': './downloads/%(playlist_title)s/%(playlist_index)s - %(title)s.%(ext)s',
    'format': 'bestvideo+bestaudio/best',  # Tries best quality with audio
    'merge_output_format': 'mp4',  # Ensures output is MP4 if merging
    'ignoreerrors': True,  # Continue even if some videos fail
    'playlistend': None,   # Download full playlist
    'noplaylist': False,   # Make sure it's treated as a playlist
}

# Download the playlist
with yt_dlp.YoutubeDL(ydl_opts) as ydl:
    ydl.download([playlist_url])

print("\n✅ All videos downloaded.")
