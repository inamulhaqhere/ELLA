ELLA Voice & HUD Assistant — Windows Local Setup
=================================================

Quick Start (3 steps):
1. Extract this entire ZIP folder anywhere (e.g. Desktop\ELLA or C:\ELLA).
2. Double-click INSTALL.bat
   - Installs Node.js LTS automatically (via winget) if not installed.
   - Installs dependencies and builds the local HUD app.
   - Adds an "ELLA Assistant" shortcut on your Desktop.
   - Starts the local server and opens http://localhost:3000.
3. Inside ELLA, open SYSTEMS > KEYS and paste:
   - GEMINI_API_KEY   (Google AI Studio key for Gemini brain + live web grounding)
   - ELLA_ELEVEN_KEY  (ElevenLabs key for Jessica voice)

Daily Launch:
- Double-click the "ELLA Assistant" Desktop shortcut (or START-ELLA.bat).
- Chrome or Microsoft Edge gives the best microphone and voice experience on localhost.

Notes:
- Keys are stored locally inside var\keys.json on your computer only.
- Port used: http://localhost:3000
