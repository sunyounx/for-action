@echo off
setlocal

cd /d C:\Users\Echo\Desktop\Project\copy-keyword-automation

REM (선택) Teams 전송 차단
set DISABLE_TEAMS_SEND=0

REM 실행 + 로그
python main.py --source sheets --force-refresh >> logs\scheduled_%DATE:~0,4%%DATE:~5,2%%DATE:~8,2%.log 2>&1