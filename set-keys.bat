@echo off
title ELLA -- set API keys
setlocal
echo.
echo   ELLA  -  KEY SETUP
echo   ------------------------------------------------
echo   Paste each key when asked. Press Enter to skip one.
echo   Right-click inside this window to paste.
echo   Nothing is sent anywhere: setx saves it for your Windows user.
echo   After the last question, close ELLA's black window and
echo   double-click start.bat again so she picks the keys up.
echo.

set "VAL="
echo   Claude  -  https://console.anthropic.com  (API Keys)
set /p VAL="   ANTHROPIC_API_KEY  : "
if defined VAL setx ANTHROPIC_API_KEY "%VAL%" >nul
if defined VAL echo     saved.
echo.

set "VAL="
echo   OpenAI  -  https://platform.openai.com/api-keys
set /p VAL="   OPENAI_API_KEY     : "
if defined VAL setx OPENAI_API_KEY "%VAL%" >nul
if defined VAL echo     saved.
echo.

set "VAL="
echo   Gemini  -  https://aistudio.google.com  (Get API key)
set /p VAL="   GEMINI_API_KEY     : "
if defined VAL setx GEMINI_API_KEY "%VAL%" >nul
if defined VAL echo     saved.
setx ELLA_GEMINI_MODEL "gemini-flash-latest" >nul
echo     model pinned to gemini-flash-latest (older names are retired by Google).
echo.

set "VAL="
echo   ElevenLabs  -  https://elevenlabs.io  (Profile, API Keys)
set /p VAL="   ELLA_ELEVEN_KEY    : "
if defined VAL setx ELLA_ELEVEN_KEY "%VAL%" >nul
if defined VAL echo     saved.
echo.

set "VAL="
echo   MiniMax  -  https://platform.minimax.io  (API keys)
set /p VAL="   ELLA_MINIMAX_KEY   : "
if defined VAL setx ELLA_MINIMAX_KEY "%VAL%" >nul
if defined VAL echo     saved.
echo.

set "VAL="
echo   MiniMax group id  -  shown on the same MiniMax API keys page
set /p VAL="   ELLA_MINIMAX_GROUP : "
if defined VAL setx ELLA_MINIMAX_GROUP "%VAL%" >nul
if defined VAL echo     saved.
echo.

echo   ------------------------------------------------
echo   Done. Now: close ELLA's black window, start start.bat again.
echo   Then open  http://127.0.0.1:3000/selftest  in Chrome
echo   and press Run server check, then Test microphone.
echo.
pause
