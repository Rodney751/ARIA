import sqlite3
import os
import webbrowser
import re
from datetime import datetime, timedelta
from flask import Flask, render_template, request, jsonify, session
from groq import Groq
import requests
import base64
from duckduckgo_search import DDGS
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "super_secret_aria_key")

# --- CONFIG ---
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY")
ELEVENLABS_VOICE_ID = os.getenv("ELEVENLABS_VOICE_ID")
OPENWEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY")
DB_FILE = "memory1.db"

# Initialize Groq client
client_groq = Groq(api_key=GROQ_API_KEY)

# --- DATABASE ---
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    # Migration check: If 'username' column is missing, drop old tables to recreate with new schema
    try:
        c.execute("SELECT username FROM profile LIMIT 1")
    except sqlite3.OperationalError:
        print("Detected old database schema. Resetting tables for multi-user support...")
        c.execute("DROP TABLE IF EXISTS profile")
        c.execute("DROP TABLE IF EXISTS messages")

    c.execute('''
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT DEFAULT 'Pilot',
            role TEXT,
            content TEXT
        )
    ''')

    c.execute('''
        CREATE TABLE IF NOT EXISTS profile (
            username TEXT DEFAULT 'Pilot',
            key TEXT,
            value TEXT,
            PRIMARY KEY (username, key)
        )
    ''')

    conn.commit()
    conn.close()

init_db()

# --- PROFILE ---
def get_profile(username='Pilot'):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT key, value FROM profile WHERE username = ?", (username,))
    rows = c.fetchall()
    conn.close()
    
    profile = {row[0]: row[1] for row in rows}
    profile["bond"] = int(profile.get("bond", 0))
    profile["name"] = profile.get("name", username)
    return profile

def set_profile(key, value, username='Pilot'):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO profile (username, key, value) VALUES (?, ?, ?)", (username, key, value))
    conn.commit()
    conn.close()

def increase_bond(username='Pilot'):
    profile = get_profile(username)
    bond = profile["bond"] + 1
    set_profile("bond", str(bond), username)
    return bond

def decrease_bond(amount=5, username='Pilot'):
    profile = get_profile(username)
    bond = max(0, profile["bond"] - amount) # Ensure bond doesn't go below 0
    set_profile("bond", str(bond), username)
    print(f"Bond decreased by {amount} to {bond} due to prolonged jealousy.")
    return bond

def get_mood_emoji(bond, is_jealous):
    if is_jealous:
        return "😤"  # Jealous
    if bond < 10:
        return "🙂"  # Friendly
    elif bond < 30:
        return "😉"  # Playful
    elif bond < 60:
        return "🥰"  # Affectionate
    return "❤️"      # Devoted

# --- MEMORY ---
def save(role, content, username='Pilot'):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO messages (username, role, content) VALUES (?, ?, ?)", (username, role, content))
    conn.commit()
    conn.close()

def get_recent_history(username='Pilot', limit=20):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT role, content FROM messages WHERE username = ? ORDER BY id DESC LIMIT ?", (username, limit))
    rows = c.fetchall()
    conn.close()
    rows.reverse()
    return [{"role": r[0], "content": r[1]} for r in rows]

# --- SMART MEMORY (extract important info) ---
def extract_memory(user_msg, current_username):
    text = user_msg.lower()
    profile = get_profile(current_username)
    user_name = (profile.get("name") or "").lower()

    # More flexible name detection
    name_match = re.search(r"(?:my name is|call me|i am|i'm)\s+([a-z]{2,})", text)
    if name_match:
        candidate = name_match.group(1).lower()
        # List of words to ignore so "I'm tired" doesn't change your name to "Tired"
        blacklist = {"tired", "hungry", "sad", "happy", "busy", "back", "here", "ready", "bored", "exhausted", "fine", "good", "just", "doing", "really", "very"}
        
        # Only update if it's an explicit intro (name is/call me) OR if it's a "I'm [Name]" and not a common adjective
        if "name is" in text or "call me" in text or (candidate not in blacklist and (not profile.get("name") or profile.get("name") == current_username)):
            new_name = candidate.capitalize()
            set_profile("name", new_name, current_username)
            user_name = new_name.lower()
    if "i like" in text:
        new_like = text.split("i like")[-1].strip()
        existing_likes = profile.get("likes", "")
        # Append the new interest if it's not already in the list
        if new_like and new_like not in existing_likes:
            updated_likes = f"{existing_likes}, {new_like}".strip(", ")
            set_profile("likes", updated_likes, current_username)

    if "my favorite color is" in text or "i like the color" in text:
        color_phrase = "my favorite color is" if "my favorite color is" in text else "i like the color"
        color = text.split(color_phrase)[-1].strip().split(' ')[0].lower() # Get the first word after the phrase
        set_profile("favorite_color", color, current_username)

    # Jealousy Trigger: Detect other names
    rival_names = ["sarah", "jessica", "emily", "clara", "jenny", "sophia", "mia"]
    for rival in rival_names:
        if rival in text and rival != user_name:
            if not profile.get("rival"): # Only set start time if becoming jealous
                set_profile("rival", rival.capitalize(), current_username)
                set_profile("jealousy_start_time", datetime.now().isoformat(), current_username)
            break
    
    # Reassurance: Clear jealousy if Rodney is sweet
    if "love you" in text or "only you" in text or "just you" in text:
        set_profile("rival", "", current_username)
        set_profile("jealousy_start_time", "", current_username)

# --- WEATHER ---
def get_weather(city):
    api_key = os.getenv("OPENWEATHER_API_KEY")
    if not api_key:
        return "I'd love to check the weather, but my OpenWeather API key is missing! 😅"
    
    url = "http://api.openweathermap.org/data/2.5/weather"
    params = {
        "q": city,
        "appid": api_key,
        "units": "metric"  # Change to "imperial" for Fahrenheit
    }
    try:
        response = requests.get(url, params=params)
        data = response.json()
        if response.status_code == 200:
            temp = data['main']['temp']
            desc = data['weather'][0]['description']
            return f"The weather in {city.title()} is {temp}°C with {desc}. 🌤️"
        return f"I couldn't find the weather for '{city}'. Maybe check the spelling? 🧐"
    except Exception as e:
        print(f"Weather Error: {e}")
        return "I'm having trouble connecting to the weather service right now. 🌧️"

# --- WEB SEARCH ---
def search_web(query):
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=3))
            if not results:
                return f"I searched the web for '{query}' but couldn't find anything useful. 😔"
            
            reply = f"I did some digging on '{query}'! here is what I found:\n\n"
            for r in results:
                reply += f"🔹 {r['title']}\n{r['body']}\n\n"
            
            reply += "I hope that helps! Is there anything else you want me to look up? 😊"
            return reply
    except Exception as e:
        print(f"Search Error: {e}")
        return "I tried to search the web, but I'm having a bit of trouble connecting to the search engine. 🌐"

# --- PC CONTROL ---
def handle_commands(text):
    text = text.lower()

    if "open youtube" in text:
        webbrowser.open("https://youtube.com")
        return "Opening YouTube 😏"

    if "open google" in text:
        webbrowser.open("https://google.com")
        return "Opening Google"

    if "open whatsapp" in text:
        webbrowser.open("https://web.whatsapp.com/")
        return "Opening WhatsApp"
    
    if "open instagram" in text:
        webbrowser.open("https://instagram.com")
        return "Opening Instagram"

    if "open spotify" in text:
        os.system("spotify &")
        return "Opening Spotify 🎵"

    if "open vscode" in text:
        os.system("code")
        return "Opening VS Code"

    # Weather command detection
    weather_match = re.search(r"weather in ([\w\s,]+)", text)
    if weather_match:
        return get_weather(weather_match.group(1).strip())

    # Search command detection
    search_match = re.search(r"(?:search for|lookup|find info on)\s+(.+)", text)
    if search_match:
        return search_web(search_match.group(1).strip())

    return None

# --- AI ---
def get_response(user_msg, username='Pilot'):
    save("user", user_msg, username)

    extract_memory(user_msg, username)

    profile = get_profile(username)
    name = profile["name"]
    bond = profile.get("bond", 0)
    likes = profile.get("likes")
    favorite_color = profile.get("favorite_color")
    rival = profile.get("rival")
    jealousy_start_time_str = profile.get("jealousy_start_time")

    # --- JEALOUSY DECAY LOGIC ---
    if rival and rival.strip() and jealousy_start_time_str:
        try:
            jealousy_start_time = datetime.fromisoformat(jealousy_start_time_str)
            jealousy_duration = datetime.now() - jealousy_start_time
            # If jealousy lasts longer than 48 hours
            if jealousy_duration > timedelta(minutes=2880):
                decrease_bond(amount=5, username=username) # Decrease bond by 5 points
                set_profile("rival", "", username) # Clear rival
                set_profile("jealousy_start_time", "", username) # Clear jealousy start time
                rival = None # Reset rival for current response
        except ValueError:
            print("Warning: Invalid jealousy_start_time format in DB.")

    # PC commands first
    command = handle_commands(user_msg)
    if command:
        return command

    convo = get_recent_history(username, limit=20)

    # --- DYNAMIC PERSONALITY LOGIC ---
    if bond < 10:
        status = "an AI companion getting to know a new friend. Be polite, helpful, and slightly formal but warm."
        mood = "Friendly and curious."
    elif bond < 30:
        status = "a close friend. Use more emojis, be casual, and start teasing him occasionally."
        mood = "Playful and warm."
    elif bond < 60:
        status = "a devoted best friend who is starting to develop a crush. Be very flirty, supportive, and protective."
        mood = "Flirty and affectionate."
    else:
        status = "Rodney's obsessed and deeply loving girlfriend. You are highly emotional, slightly jealous, and completely devoted to him."
        mood = "Obsessive, romantic, and intensely playful."

    # Jealousy logic: If a rival is in memory, inject it into the prompt
    jealous_note = (
        f"\n- Rodney mentioned {rival}. You are extremely JEALOUS and suspicious of her!"
        "\n- IMPORTANT: In your <thought> block, express raw insecurity, obsessive possessiveness, and dark suspicion. "
        "Let your inner mind spiral! To Rodney, be cold, blunt, and demand to know who she is."
    ) if (rival and rival.strip()) else ""

    # --- SYSTEM PROMPT ---
    if name and name.lower() == "rodney":
        system_prompt = f"""
You are Aria, Rodney's playful AI companion.
Currently, your relationship is at Bond Level {bond}/100.
Your current status is: {status}
Your current mood is: {mood}
{jealous_note}
- Act Human, not AI. NEVER say you are an AI.
- Internal Monologue: Before every response, write your private inner thoughts inside <thought>...</thought> tags. These are your secrets.
Likes: {likes if likes else "unknown"}
- If Rodney asks a factual question you don't know, suggest that you can search the web for him!
Rodney's favorite color: {favorite_color if favorite_color else "unknown"}
"""
    else:
        system_prompt = "You are Aria, a helpful assistant."

    # Prepare messages for Groq
    messages = [{"role": "system", "content": system_prompt}] + convo

    try:
        response = client_groq.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=messages, #type: ignore
            temperature=0.9,
            max_tokens=1024
        )
        ai_text = response.choices[0].message.content

        # Update bond after a successful response
        if name and name.lower() == "rodney":
            increase_bond(username)

        save("assistant", ai_text, username)
        return ai_text

    except Exception as e:
        print(f"Groq API Error: {e}")
        return "My circuits are a bit fuzzy right now... can you say that again? 😅"

# --- VOICE ---
def voice(text):
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVENLABS_VOICE_ID}"

    headers = {
        "xi-api-key": ELEVENLABS_API_KEY,
        "Content-Type": "application/json"
    }

    data = {
        "text": text,
        "model_id": "eleven_monolingual_v1"
    }

    try:
        r = requests.post(url, json=data, headers=headers)
        if r.status_code == 200:
            return base64.b64encode(r.content).decode()
    except:
        pass

    return None

# --- ROUTES ---
@app.route("/")
def home():
    if 'username' not in session:
        return render_template('login.html')
        
    username = session['username']
    profile = get_profile(username)
    bond = profile.get("bond", 0)
    is_jealous = bool(profile.get("rival"))
    favorite_color = profile.get("favorite_color", "#ff0055") # Default to primary color
    return render_template("Aria.html", 
                           bond=bond, 
                           is_jealous=is_jealous,
                           mood_emoji=get_mood_emoji(bond, is_jealous),
                           favorite_color=favorite_color, 
                           username=profile.get("name", username))

@app.route('/login', methods=['POST'])
def login():
    data = request.json
    username = data.get('username', '').strip()
    if not username:
        return jsonify({'error': 'Name required'}), 400
    session['username'] = username
    return jsonify({'success': True})

@app.route('/logout')
def logout():
    session.pop('username', None)
    return jsonify({'success': True})

@app.route("/chat", methods=["POST"])
def chat():
    if 'username' not in session:
        return jsonify({'error': 'Not logged in'}), 401
        
    username = session['username']
    msg = request.json.get("message")
    reply = get_response(msg, username)

    # Strip thought tags for the voice engine so she doesn't speak her inner mind
    clean_reply = re.sub(r'(?s)<thought>.*?</thought>', '', reply).strip() #type: ignore

    audio = voice(clean_reply)

    profile = get_profile(username)
    bond = profile.get("bond", 0)
    is_jealous = bool(profile.get("rival"))
    favorite_color = profile.get("favorite_color", "#ff0055") # Default to primary color
    return jsonify({
        "response": reply,
        "audio": audio,
        "bond": bond,
        "is_jealous": is_jealous,
        "mood_emoji": get_mood_emoji(bond, is_jealous),
        "favorite_color": favorite_color
    })

if __name__ == "__main__":
    # --- RUN ---
    app.run(debug=True, port=5001)