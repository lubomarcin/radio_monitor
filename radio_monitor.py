#!/usr/bin/env python3
"""
Radio Stream Monitor with Whisper and Email Notifications
Monitors a radio stream continuously with no gaps, transcribes audio, and sends alerts for keywords
"""

import os
import sys
import time
import subprocess
import smtplib
import threading
import queue
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from dotenv import load_dotenv
import whisper

# Load environment variables from .env file
load_dotenv()

# Configuration
STREAM_URL = os.getenv('RADIO_STREAM_URL')
EMAIL_ADDRESS = os.getenv('EMAIL_ADDRESS')
EMAIL_PASSWORD = os.getenv('EMAIL_PASSWORD')
NOTIFY_EMAIL = os.getenv('NOTIFY_EMAIL')

# Keywords to monitor for (case-insensitive) - SLOVAK
KEYWORDS = {
    'traffic': ['xxxx'],
    'breaking_news': ['yyyyy'],
    'contest': ['šťastná', 'sťastnú', 'násobná', 'hodina', 'hodinka', 'začína' ],
    'weather': ['zzzzz']
}

# Check configuration
if not all([STREAM_URL, EMAIL_ADDRESS, EMAIL_PASSWORD, NOTIFY_EMAIL]):
    print("ERROR: Missing configuration in .env file")
    print("Required: RADIO_STREAM_URL, EMAIL_ADDRESS, EMAIL_PASSWORD, NOTIFY_EMAIL")
    sys.exit(1)

# Load Whisper model (runs once)
print("Loading Whisper model... (this takes ~30 seconds on first run)")
model = whisper.load_model("small")  # "small" for better Slovak accuracy
print("✓ Whisper loaded")


def download_audio_chunk(duration=15):
    """
    Download audio from stream using ffmpeg
    duration: seconds of audio to capture
    returns: path to downloaded .wav file
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_file = f"audio_chunk_{timestamp}.wav"
    
    try:
        # Use ffmpeg to capture audio from stream
        cmd = [
            'ffmpeg',
            '-i', STREAM_URL,
            '-t', str(duration),  # capture for N seconds
            '-q:a', '9',  # lower quality = smaller file = faster
            '-acodec', 'libmp3lame',
            '-ac', '1',  # mono
            '-ar', '16000',  # 16kHz sample rate
            output_file,
            '-y',  # overwrite without asking
            '-loglevel', 'error'  # suppress ffmpeg verbose output
        ]
        
        subprocess.run(cmd, check=True, timeout=duration + 10)
        return output_file
    except subprocess.TimeoutExpired:
        print("Audio capture timeout")
        return None
    except Exception as e:
        print(f"Error downloading audio: {e}")
        return None


def transcribe_audio(audio_file):
    """
    Transcribe audio file using Whisper (Slovak)
    returns: transcribed text
    """
    try:
        result = model.transcribe(audio_file, language="sk")
        return result['text']
    except Exception as e:
        print(f"Error transcribing: {e}")
        return ""
    finally:
        # Clean up audio file
        if os.path.exists(audio_file):
            os.remove(audio_file)


def find_keywords(text):
    """
    Find matching keywords in transcribed text
    returns: list of (category, matched_phrases)
    """
    text_lower = text.lower()
    matches = []
    
    for category, keywords in KEYWORDS.items():
        found = [kw for kw in keywords if kw in text_lower]
        if found:
            matches.append((category, found))
    
    return matches


def send_email(subject, body):
    """
    Send email notification
    """
    try:
        msg = MIMEMultipart()
        msg['From'] = EMAIL_ADDRESS
        msg['To'] = NOTIFY_EMAIL
        msg['Subject'] = subject
        
        msg.attach(MIMEText(body, 'plain'))
        
        # Connect to Gmail's SMTP server
        server = smtplib.SMTP_SSL('smtp.gmail.com', 465)
        server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
        server.send_message(msg)
        server.quit()
        
        print(f"✓ Email sent: {subject}")
        return True
    except Exception as e:
        print(f"✗ Failed to send email: {e}")
        return False


def audio_capture_thread(audio_queue, chunk_duration=15):
    """
    Thread that continuously captures audio chunks
    No gaps - starts next capture immediately after previous finishes
    """
    chunk_number = 0
    
    while True:
        try:
            chunk_number += 1
            timestamp = datetime.now().strftime("%H:%M:%S")
            
            # Capture audio chunk
            audio_file = download_audio_chunk(duration=chunk_duration)
            
            if audio_file:
                # Put in queue for transcription thread to process
                audio_queue.put((chunk_number, audio_file, timestamp))
            else:
                print(f"[{timestamp}] ✗ Failed to capture audio chunk {chunk_number}")
                time.sleep(2)  # Retry after 2 seconds
        
        except Exception as e:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] ✗ Capture error: {e}")
            time.sleep(2)


def transcription_thread(audio_queue, model):
    """
    Thread that continuously processes audio chunks
    Processes chunks as soon as they're captured
    """
    while True:
        try:
            # Wait for audio to transcribe (blocking)
            chunk_number, audio_file, capture_time = audio_queue.get(timeout=5)
            
            process_time = datetime.now().strftime("%H:%M:%S")
            print(f"\n[{process_time}] Processing chunk #{chunk_number} (captured at {capture_time})")
            
            # Transcribe
            print(f"  Transcribing...", end=" ", flush=True)
            text = transcribe_audio(audio_file)
            
            if not text or text.strip() == "":
                print("✗ (no speech detected)")
                continue
            
            print("✓")
            
            # Show what was transcribed (first 100 chars)
            preview = text[:100].replace('\n', ' ')
            print(f"    Heard: \"{preview}...\"")
            
            # Check for keywords
            matches = find_keywords(text)
            
            if matches:
                print(f"  ⚠ ALERT DETECTED:")
                for category, keywords_found in matches:
                    print(f"    • {category.upper()}: {', '.join(keywords_found)}")
                
                # Send notification email
                subject = f"🚨 Radio Alert: {', '.join([m[0] for m in matches])}"
                body = f"""Radio Stream Alert

Detected: {', '.join([m[0].upper() for m in matches])}

Transcribed text:
{text}

Capture time: {capture_time}
Alert time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
"""
                send_email(subject, body)
        
        except queue.Empty:
            # No audio to process, wait and check again
            continue
        except Exception as e:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] ✗ Processing error: {e}")


def monitor_stream(chunk_duration=15):
    """
    Main monitoring function using two threads:
    - Capture thread: Continuously downloads audio (NO GAPS)
    - Processing thread: Transcribes and checks for keywords (SLOVAK)
    
    chunk_duration: seconds of audio per chunk (15 is good balance for Slovak)
    """
    
    print(f"\n{'='*70}")
    print(f"Radio Stream Monitor Started (Continuous, No Gaps)")
    print(f"Stream: {STREAM_URL}")
    print(f"Chunk duration: {chunk_duration} seconds")
    print(f"Language: Slovak")
    print(f"Monitoring for: {', '.join(KEYWORDS.keys())}")
    print(f"{'='*70}")
    print(f"\nNote: Capture and processing happen in parallel")
    print(f"Gaps eliminated - continuous monitoring!\n")
    
    # Create a queue to pass audio files between threads
    audio_queue = queue.Queue(maxsize=3)  # Keep up to 3 chunks buffered
    
    # Start capture thread (continuously downloads audio)
    capture = threading.Thread(
        target=audio_capture_thread,
        args=(audio_queue, chunk_duration),
        daemon=True
    )
    capture.start()
    
    # Start processing thread (transcribes and checks keywords)
    processor = threading.Thread(
        target=transcription_thread,
        args=(audio_queue, model),
        daemon=True
    )
    processor.start()
    
    # Keep main thread alive
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    try:
        # Start continuous monitoring with 15 second chunks (no gaps between chunks)
        # Adjust chunk_duration if needed:
        # 10s = More responsive alerts, more processing
        # 15s = Balanced (recommended for Slovak)
        # 30s = Less responsive, lighter CPU usage
        # 60s = Very light monitoring
        monitor_stream(chunk_duration=15)
    except KeyboardInterrupt:
        print("\n\nMonitor stopped by user")
        sys.exit(0)