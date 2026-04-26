# Aria AI Companion

Aria is a personalized AI companion built with Flask and Groq. She features a dynamic personality system, relationship bond tracking, and a "jealousy" mechanic.

## Features
- **Dynamic Personality:** Aria's behavior evolves from "Friendly" to "Obsessive" based on a Bond score.
- **Memory Persistence:** Uses SQLite to remember names, likes, and favorite colors.
- **Voice Integration:** Supports ElevenLabs for human-like speech.
- **PC Control:** Command-based triggers to open YouTube, Spotify, and VS Code.
- **Weather Updates:** Check real-time weather for any city.

## Setup
1. Install dependencies: `pip install -r requirements.txt`
2. Create a `.env` file with your `GROQ_API_KEY`, `ELEVENLABS_API_KEY`, and `OPENWEATHER_API_KEY`.
3. Run the app: `python Aria.py`