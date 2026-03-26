from google_auth_oauthlib.flow import InstalledAppFlow

CLIENT_CONFIG = {
    "installed": {
        "client_id": "88789469459-7rvgl10gb5dcvtvo9er76s4lansb6sp2.apps.googleusercontent.com",
        "client_secret": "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",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"]
    }
}

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
]

flow = InstalledAppFlow.from_client_config(CLIENT_CONFIG, SCOPES)
creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")

print("\n=== COPY THESE ===")
print("GOOGLE_OAUTH_CLIENT_ID=", CLIENT_CONFIG["installed"]["client_id"])
print("GOOGLE_OAUTH_CLIENT_SECRET=", CLIENT_CONFIG["installed"]["client_secret"])
print("GOOGLE_OAUTH_REFRESH_TOKEN=", creds.refresh_token)