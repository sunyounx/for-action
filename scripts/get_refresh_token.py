import os
from google_auth_oauthlib.flow import InstalledAppFlow

# 1. 화면에 있던 정보 수동 입력
client_config = {
    "installed": {
        "client_id": "88789469459-7rvgl10gb5dcvtvo9er76s4lansb6sp2.apps.googleusercontent.com",
        "project_id": "copy-keyword-automation",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
        # TODO: image_246263.png 하단 '클라이언트 보안 비밀번호' 옆 복사 아이콘 눌러서 따옴표 안에 넣으세요
        "client_secret": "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" 
    }
}

# 2. 필요한 권한 (시트 & 드라이브)
SCOPES = [
    'https://www.googleapis.com/auth/spreadsheets',
    'https://www.googleapis.com/auth/drive'
]

def get_refresh_token():
    # 파일 대신 client_config 딕셔너리 사용
    flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
    creds = flow.run_local_server(port=0)
    
    print("\n" + "="*50)
    print("새로운 리프레시 토큰입니다:")
    print(creds.refresh_token)
    print("="*50)

if __name__ == '__main__':
    get_refresh_token()