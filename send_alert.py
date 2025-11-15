import requests
import json
import time

# --- CONFIGURATION (YOUR CUSTOM URL) ---
# Your Slack Webhook URL:
webhook_url = "YOUR_WEBHOOK_HERE"


# Replace with the Slack user or group name to mention (e.g., "U12345" or "team-nurse")
CONTACT_PERSON_SLACK_HANDLE = "team-nurse" 

# Debounce Alert Timer (Prevent spamming the Slack channel)
LAST_ALERT_TIME = 0
ALERT_DEBOUNCE_SECONDS = 20 

def send_emergency_alert(patient_id, location, contact_person, current_mode):
    """
    Sends a formatted alert message to a Slack channel via a Webhook.
    """
    global LAST_ALERT_TIME

    # Check for placeholder URL
    if SLACK_WEBHOOK_URL == "YOUR_SLACK_WEBHOOK_URL_HERE":
        print("[SLACK ALERT ERROR] ALERT BLOCKED: Please replace 'YOUR_SLACK_WEBHOOK_URL_HERE' in send_alert.py with your actual Webhook URL.")
        return False
    
    current_time = time.time()
    # Debounce check
    if current_time - LAST_ALERT_TIME < ALERT_DEBOUNCE_SECONDS:
        print(f"[SLACK ALERT] Alert debounced. Skipping for {ALERT_DEBOUNCE_SECONDS}s.")
        return False
    
    LAST_ALERT_TIME = current_time
    
    # 1. Customize the message based on the input mode
    if current_mode == 1:
        # Matches the 1.5s hold time in main.py
        trigger = "Vision Control (Eyes Closed for 1.5s Straight Hold)" 
        title = "🚨 URGENT: EMERGENCY ASSISTANCE REQUIRED"
        message_detail = "Patient needs some emergency assistance. Please go to them immediately."
    elif current_mode == 2:
        trigger = "Voice Command ('Call Nurse')"
        title = "🛎️ ASSISTANCE REQUEST: Patient Calling"
        message_detail = "Patient is calling. Please go to them."
    elif current_mode == 4:
        trigger = "Patient Request (Voice Command)"
        title = "💧 PATIENT REQUEST: Glass of Water"
        message_detail = "Patient has requested a glass of water. Please assist them."
    else:
        trigger = "Unknown Trigger"
        title = "❓ UNKNOWN SYSTEM ALERT"
        message_detail = "System triggered an alert from an unexpected source."


    # 2. Construct the Slack message payload using Block Kit
    slack_data = {
        # The main mention text for the notification
        "text": f"🚨 *{title}* for <@{CONTACT_PERSON_SLACK_HANDLE}>", 
        "blocks": [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": title
                }
            },
            {
                "type": "section",
                "fields": [
                    {
                        "type": "mrkdwn",
                        "text": f"*Patient ID:*\n{patient_id}"
                    },
                    {
                        "type": "mrkdwn",
                        "text": f"*Location:*\n{location}"
                    },
                    {
                        "type": "mrkdwn",
                        "text": f"*Triggered By:*\n{trigger}"
                    }
                ]
            },
            {
                "type": "divider"
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    # Display the specific required action
                    "text": f"*{message_detail}*\n\nAlert sent to <@{CONTACT_PERSON_SLACK_HANDLE}>." 
                }
            }
        ]
    }

    # 3. Send the POST request to the Webhook URL
    try:
        response = requests.post(
            SLACK_WEBHOOK_URL, data=json.dumps(slack_data),
            headers={'Content-Type': 'application/json'}
        )
        
        if response.status_code == 200:
            print(f"[SLACK ALERT] Alert successfully sent to Slack for {patient_id}!")
            return True
        else:
            print(f"[SLACK ALERT ERROR] Request failed with status {response.status_code}. Response: {response.text}")
            return False

    except requests.exceptions.RequestException as e:
        print(f"[SLACK ALERT ERROR] Connection error when trying to send Slack alert: {e}")
        return False
    except Exception as e:
        print(f"[SLACK ALERT ERROR] An unexpected error occurred in send_emergency_alert: {e}")
        return False

if __name__ == '__main__':
    # Test the slack alert (Mode 4 - Water Request)
    print("Testing Slack alert function (Mode 4 - Water Request)...")
    send_emergency_alert("P-TEST-123", "Test Lab", CONTACT_PERSON_SLACK_HANDLE, current_mode=4)
