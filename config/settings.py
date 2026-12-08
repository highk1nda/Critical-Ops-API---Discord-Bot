import os

from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN          = os.getenv("DISCORD_TOKEN")
COPS_API_KEY           = os.getenv("COPS_API_KEY")  # cops_ + 48 hex, Critical Ops API v2
COPS_BACKUP_API_KEY    = os.getenv("COPS_BACKUP_API_KEY")  # used only if the main key is rejected (401)
SUPABASE_URL           = os.getenv("SUPABASE_URL")
SUPABASE_KEY           = os.getenv("SUPABASE_KEY")
YOUTUBE_CLIENT_ID      = os.getenv("YOUTUBE_CLIENT_ID")
YOUTUBE_CLIENT_SECRET  = os.getenv("YOUTUBE_CLIENT_SECRET")
YOUTUBE_REFRESH_TOKEN  = os.getenv("YOUTUBE_REFRESH_TOKEN")
