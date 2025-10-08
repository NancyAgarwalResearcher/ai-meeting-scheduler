from flask import Flask, redirect, request, session
from flask import render_template, url_for, jsonify
import json
import os
from googleapiclient.discovery import build
#import datetime
import pickle
import google_auth_oauthlib.flow
import googleapiclient.discovery
from googleapiclient.discovery import build
import requests
from dateutil import tz
from datetime import datetime, timedelta, timezone
SCOPES = [
    'openid',
    'https://www.googleapis.com/auth/userinfo.email',
    'https://www.googleapis.com/auth/userinfo.profile',
    'https://www.googleapis.com/auth/calendar'
]

os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1' 
if not os.path.exists("token_store"):
    os.makedirs("token_store")

app = Flask(__name__)
app.secret_key = '3E3ADcdZNc5_WURLdz3FsaiL79nIB0ppdRv0YuCIFaw'  # Change this to a real secret in production
def to_utc(dt):
    return dt.astimezone(tz.UTC).replace(tzinfo=None)



def load_all_user_tokens(token_dir="token_store"):
    users = {}
    for filename in os.listdir(token_dir):
        if filename.endswith(".pickle"):
            with open(os.path.join(token_dir, filename), 'rb') as token_file:
                creds = pickle.load(token_file)
                
                # Try to fetch the email
                try:
                    from googleapiclient.discovery import build
                    service = build('oauth2', 'v2', credentials=creds)
                    user_info = service.userinfo().get().execute()
                    email = user_info['email']
                    users[email] = creds
                except Exception as e:
     
                    print(f"Could not get email from {filename}: {e}")
    
    print("Loaded tokens for:", list(users.keys()))
    return users
def get_busy_slots(service, email, time_min, time_max):
    body = {
        "timeMin": time_min.isoformat().replace('+00:00', 'Z'),
        "timeMax": time_max.isoformat().replace('+00:00', 'Z'),
        "items": [{"id": email}]
    }
    events = service.freebusy().query(body=body).execute()
    return events['calendars'][email]['busy']
def find_common_slot(busy_dict, start_time, end_time, slot_minutes=60):
    slot_duration = timedelta(minutes=slot_minutes)
    current = start_time

    while current + slot_duration <= end_time:
        slot_start = current
        slot_end = current + slot_duration
        slot_ok = True

        for busy_list in busy_dict.values():
            for b in busy_list:
                b_start = datetime.fromisoformat(b['start'].replace("Z", "+00:00"))
                b_end = datetime.fromisoformat(b['end'].replace("Z", "+00:00"))

                # Check for any overlap
                if not (slot_end <= b_start or slot_start >= b_end):
                    slot_ok = False
                    break
            if not slot_ok:
                break

        if slot_ok:
            # Return ISO strings in UTC (RFC3339 format for Google Calendar)
            return (
                slot_start.isoformat().replace("+00:00", "Z"),
                slot_end.isoformat().replace("+00:00", "Z")
            )

        current += timedelta(minutes=30)  # check next slot

    return None, None
@app.route('/')
def index():
    return render_template('dashboard.html')

REQUEST_FILE = 'requested_emails.json'

@app.errorhandler(400)
def handle_invalid_redirect(error):
    return redirect(url_for('unauthorized'))

@app.route('/unauthorized')
def unauthorized():
    return render_template("unauthorized.html")

@app.route('/request_access', methods=['POST'])
def request_access():
    email = request.form.get('email')
    if email:
        if not os.path.exists(REQUEST_FILE):
            with open(REQUEST_FILE, 'w') as f:
                json.dump([], f)

        with open(REQUEST_FILE, 'r+') as f:
            data = json.load(f)
            if email not in data:
                data.append(email)
                f.seek(0)
                json.dump(data, f)
                f.truncate()
        return jsonify({"message": " Your request has been sent to the admin."})
    return jsonify({"message": "Invalid email."}), 400

@app.route('/check_access', methods=['GET'])
def check_access():
    email = request.args.get('email')
    if not email:
        return jsonify({"message": "Email not provided."}), 400
    # simulate admin-approved list
    with open('credentials.json') as f:
        allowed_redirects = json.load(f)
    approved = any(email in s for s in str(allowed_redirects))
    return jsonify({"message": "✅ Email approved." if approved else "⏳ Still pending approval."})

@app.route('/schedule_form')
def schedule_form():
    return '''
        <h2>Schedule Group Meeting</h2>
        <form action="/schedule_group" method="post">
            <label>Select Date:</label>
            <input type="date" name="meeting_date" required><br><br>

            <label>Start Time:</label>
            <input type="time" name="start_time" required><br><br>

            <label>End Time:</label>
            <input type="time" name="end_time" required><br><br>

            <input type="submit" value="Schedule Meeting">
        </form>
    '''
# Schedule the meeting
@app.route('/schedule_group', methods=['GET', 'POST'])
def schedule_group_meeting():
    from dateutil import parser

    ist = timezone(timedelta(hours=5, minutes=30))

    if request.method == 'POST':
        # Called via form (manual scheduling)
        meeting_date = request.form.get('meeting_date')
        start_time = request.form.get('start_time')
        end_time = request.form.get('end_time')

        if not (meeting_date and start_time and end_time):
            return "Please provide all fields."

        # Convert to UTC
        start_dt_ist = parser.isoparse(f"{meeting_date}T{start_time}:00").replace(tzinfo=ist)
        end_dt_ist = parser.isoparse(f"{meeting_date}T{end_time}:00").replace(tzinfo=ist)
        start_dt_utc = start_dt_ist.astimezone(timezone.utc)
        end_dt_utc = end_dt_ist.astimezone(timezone.utc)

        mode = "manual"
    else:
        # Called directly (auto scheduling)
        now_ist = datetime.now(ist)
        start_dt_ist = now_ist + timedelta(hours=1)
        end_dt_ist = now_ist + timedelta(hours=24)
        start_dt_utc = start_dt_ist.astimezone(timezone.utc)
        end_dt_utc = end_dt_ist.astimezone(timezone.utc)

        mode = "auto"

    # Load user tokens and calendar services
    user_tokens = load_all_user_tokens()
    if len(user_tokens) < 2:
        return "Need at least 2 users to schedule a group meeting."

    calendar_services = {
        email: build('calendar', 'v3', credentials=creds)
        for email, creds in user_tokens.items()
    }

    # Fetch busy slots
    busy_dict = {
        email: get_busy_slots(service, email, start_dt_utc, end_dt_utc)
        for email, service in calendar_services.items()
    }

    # Step 4: Find common free slot
    start, end = find_common_slot(busy_dict, start_dt_utc, end_dt_utc)

    if not start:
        return f" No common free time found in the selected range ({mode} mode)."

   
    first_user = list(calendar_services.keys())[0]
    service = calendar_services[first_user]

    event = {
        'summary': '🤖 Group Meeting (AI Scheduled)',
        'start': {'dateTime': start, 'timeZone': 'UTC'},
        'end': {'dateTime': end, 'timeZone': 'UTC'},
        'attendees': [{'email': email} for email in calendar_services.keys()],
        'conferenceData': {
            'createRequest': {'requestId': f"meet-{datetime.now(timezone.utc).timestamp()}"}
        }
    }

    created_event = service.events().insert(
        calendarId='primary',
        body=event,
        conferenceDataVersion=1,
        sendUpdates='all'
    ).execute()

    attendees = [att['email'] for att in created_event.get('attendees', [])]
    attendee_list = "<br>".join([f"👤 {a}" for a in attendees])

 
    return f"""
    <strong>Meeting scheduled successfully!</strong><br>
    <strong>Mode:</strong> {mode.capitalize()}<br>
    <strong>Time:</strong> {start} → {end} (UTC)<br>
    <a href="{created_event['htmlLink']}" target="_blank">Open in Google Calendar</a><br><br>
    <strong>Attendees:</strong><br>{attendee_list}
    """
@app.route('/authorize')
def authorize():
    flow = google_auth_oauthlib.flow.Flow.from_client_secrets_file(
        'credentials.json', scopes=SCOPES
    )
    flow.redirect_uri = '"https://ai-meeting-scheduler.onrender.com/callback"'

    authorization_url, state = flow.authorization_url(
        access_type='offline',
        include_granted_scopes='true',
        prompt='consent'
    )
    session['state'] = state
    return redirect(authorization_url)

def token_path_for(email: str) -> str:
    safe_email = email.replace("@", "_at_").replace(".", "_")
    return os.path.join("token_store", f"{safe_email}.pickle")

def load_credentials_by_email(email: str):
    path = token_path_for(email)
    if not os.path.exists(path):
        raise FileNotFoundError(f"No token found for {email}")
    with open(path, "rb") as f:
        return pickle.load(f)
@app.route('/events')
def list_events():
    # Prefer the currently signed-in user
    email = session.get('user_email')

    # Fallback: pick any stored token if session is empty
    if not email:
        tokens = load_all_user_tokens()
        if not tokens:
            # No tokens at all → ask user to authorize
            return redirect(url_for('authorize'))
        # pick the first available user
        email = next(iter(tokens.keys()))

    # Load that user's credentials
    try:
        creds = load_credentials_by_email(email)
    except FileNotFoundError:
        return redirect(url_for('authorize'))

    service = build('calendar', 'v3', credentials=creds)

    # List next 10 upcoming events
    now = datetime.utcnow().isoformat() + 'Z'  # RFC3339 UTC "Z"
    try:
        events_result = service.events().list(
            calendarId='primary',
            timeMin=now,
            maxResults=10,
            singleEvents=True,
            orderBy='startTime'
        ).execute()
    except Exception as e:
        return f"⚠️ Could not fetch events for {email}: {e}"

    events = events_result.get('items', [])

    # Simple HTML fallback (no template required)
    if not events:
        return f"<h2>Upcoming Events for {email}</h2><p>No upcoming events found.</p>"

    html = [f"<h2>Upcoming Events for {email}</h2><ul>"]
    for event in events:
        start = event['start'].get('dateTime', event['start'].get('date'))
        summary = event.get('summary', '(no title)')
        link = event.get('htmlLink', '#')
        html.append(f'<li>{start} — <a href="{link}" target="_blank">{summary}</a></li>')
    html.append("</ul>")
    return "".join(html)
@app.route('/callback')
def callback():
    
    error = request.args.get('error')
    if error:
        if error == 'access_denied':
            return render_template_string("""
                <h2>⚠️ Access Denied</h2>
                <p><strong>Reason:</strong> {{ reason }}</p>
                <p>You may have seen: <strong>"Access blocked: This app is not verified"</strong>.</p>
                <p>This happens when your email is not added to the list of allowed users in Google Cloud Console.</p>
                <form action="/request-access" method="POST">
                    <label for="email">Enter your email to request access:</label><br>
                    <input type="email" name="email" required>
                    <button type="submit">Request Access</button>
                </form>
                <br>
                <p><a href="/">Back to Dashboard</a></p>
            """, reason=error)

        return f"Google OAuth Error: {error}", 400
    try:
        state = session.get('state')
        if not state:
            return "Missing session state. Go to /authorize first."

        flow = google_auth_oauthlib.flow.Flow.from_client_secrets_file(
            'credentials.json',
            scopes=SCOPES,
            state=state
        )
        flow.redirect_uri = '"https://ai-meeting-scheduler.onrender.com/callback"'

        flow.fetch_token(authorization_response=request.url)
        credentials = flow.credentials

        if not credentials or not credentials.token:
            
            return "Authorization failed. No token received.", 401

        
        
        headers = {"Authorization": f"Bearer {credentials.token}"}
        response = requests.get("https://www.googleapis.com/oauth2/v2/userinfo", headers=headers)
        user_info = response.json()
        user_email = user_info.get("email")
        session['user_email'] = user_email
        safe_email = user_email.replace("@", "_at_").replace(".", "_")
        filename = f"{safe_email}.pickle"

    # Save credentials for this user
        with open(os.path.join("token_store", filename), "wb") as token_file:
            pickle.dump(credentials, token_file)
            return f"Token received. You can proceed.{ credentials.token}and   {user_info}"

    except Exception as e:
        
        return f"OAuth failed: {str(e)}", 500
    

if __name__ == '__main__':
    app.run(port=8000, debug=True)