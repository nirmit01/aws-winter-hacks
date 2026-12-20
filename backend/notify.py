"""Messaging: Bedrock (draft), Polly (voice), S3 (audio), SES/SNS (delivery).

Every AWS call is optional and wrapped, so the app still works with none of them
configured (it falls back to templates, no audio, and records nudges in-app).
"""
import datetime as dt
import os

_clients = {}

HI_MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त",
             "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]


def _client(name):
    if name not in _clients:
        import boto3

        _clients[name] = boto3.client(name)
    return _clients[name]


def _date(iso, lang):
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {HI_MONTHS[d.month - 1]}" if lang == "hi" else d.strftime("%d %b %Y").lstrip("0")


def build_message(kind, c, lang):
    """kind: 'recall' (new invite) or 'replan' (existing pledge, plan changed)."""
    date = _date(c["date"], lang)
    if lang == "hi":
        t = f"{c['start_h']:02d}:00 से {c['end_h']:02d}:00 बजे"
        if kind == "replan":
            return (f"नमस्ते {c['name']}, {c['city']} में {date} का रक्तदान शिविर ठंड और कोहरे के जोखिम के कारण "
                    f"बदला गया है। नया समय {t} है। आपके रक्त समूह {c['blood_group']} की अब भी ज़रूरत है। "
                    f"क्या आप आ सकेंगे?")
        return (f"नमस्ते {c['name']}, {c['city']} में {date} को {t} रक्तदान शिविर है ({c['venue']})। "
                f"इस सर्दी में ठंड के कारण रक्तदान कम हो रहा है और {c['blood_group']} रक्त की ज़रूरत है। "
                f"क्या आप रक्तदान कर सकेंगे?")
    t = f"{c['start_h']:02d}:00-{c['end_h']:02d}:00"
    if kind == "replan":
        return (f"Hi {c['name']}, the blood drive in {c['city']} on {date} has been updated because of "
                f"cold and fog risk. New time: {t} at {c['venue']}. Your blood group {c['blood_group']} "
                f"is still needed. Can you still make it?")
    return (f"Hi {c['name']}, {c['blood_group']} blood is needed at a drive in {c['city']} on {date}, "
            f"{t} ({c['venue']}). Cold weather is cutting donations this winter. Can you donate?")


def draft_message(kind, c, lang):
    """-> (text, 'template' | 'bedrock'). Bedrock only rewrites tone; facts are verified."""
    base = build_message(kind, c, lang)
    if os.environ.get("USE_BEDROCK") != "true":
        return base, "template"
    try:
        language = "Hindi (Devanagari)" if lang == "hi" else "English"
        prompt = (
            f"Rewrite this blood-donation message in {language}. Warm, respectful, at most 3 short sentences. "
            "Keep every fact exactly as written: the person's name, blood group, date, time, place. "
            "Do not add medical advice, promises or any new facts. Output only the message.\n\n" + base
        )
        resp = _client("bedrock-runtime").converse(
            modelId=os.environ.get("BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0"),
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 300, "temperature": 0.3},
        )
        text = resp["output"]["message"]["content"][0]["text"].strip()
        if c["name"] in text and c["blood_group"] in text and len(text) < 600:
            return text, "bedrock"
    except Exception as e:
        print("bedrock failed, using template:", e)
    return base, "template"


def make_audio(token, text, lang):
    """Polly -> S3. Returns the S3 key or None."""
    bucket = os.environ.get("AUDIO_BUCKET")
    if not bucket:
        return None
    code = "hi-IN" if lang == "hi" else "en-IN"
    try:
        polly = _client("polly")
        try:
            r = polly.synthesize_speech(
                Text=text, OutputFormat="mp3", LanguageCode=code,
                VoiceId=os.environ.get("POLLY_VOICE", "Kajal"),
                Engine=os.environ.get("POLLY_ENGINE", "neural"),
            )
        except Exception as e:  # voice/engine not available in this region -> standard Aditi
            print("polly primary voice failed, trying Aditi:", e)
            r = polly.synthesize_speech(Text=text, OutputFormat="mp3", LanguageCode=code, VoiceId="Aditi")
        key = f"audio/{token}.mp3"
        _client("s3").put_object(Bucket=bucket, Key=key, Body=r["AudioStream"].read(), ContentType="audio/mpeg")
        return key
    except Exception as e:
        print("audio failed:", e)
        return None


def audio_url(key):
    bucket = os.environ.get("AUDIO_BUCKET")
    if not (bucket and key):
        return None
    try:
        return _client("s3").generate_presigned_url(
            "get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=3600)
    except Exception as e:
        print("presign failed:", e)
        return None


def deliver(contact, subject, body):
    """Send to the donor if a channel is configured. Returns the channel name.
    Demo donors (example.com) and anyone without SES configured are recorded in-app only."""
    sender = os.environ.get("SES_SENDER")
    if sender and "@" in contact and not contact.lower().endswith("@example.com"):
        try:
            _client("ses").send_email(
                Source=sender,
                Destination={"ToAddresses": [contact]},
                Message={"Subject": {"Data": subject}, "Body": {"Text": {"Data": body}}},
            )
            return "email"
        except Exception as e:
            print("ses failed:", e)
    return "in-app"


def digest(subject, lines):
    """One SNS email to the team/organizer topic summarising a nudge batch (with confirm links)."""
    arn = os.environ.get("SNS_TOPIC_ARN")
    if not arn or not lines:
        return False
    try:
        subject = " ".join(subject.split())[:95]
        _client("sns").publish(TopicArn=arn, Subject=subject, Message="\n\n".join(lines)[:200000])
        return True
    except Exception as e:
        print("sns failed:", e)
        return False
