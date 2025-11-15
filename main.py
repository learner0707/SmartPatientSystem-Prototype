import cv2
import dlib
from scipy.spatial import distance
import time
import sys
import speech_recognition as sr
import numpy as np # For data manipulation
import win32com.client as wincl
import math # For head pose calculation

# --- IMPORT ALERT FUNCTION ---
try:
    # NOTE: This import assumes send_alert.py is in the same directory.
    from send_alert import send_emergency_alert
    print("[SETUP] Successfully imported send_emergency_alert.")
except ImportError:
    print("[SETUP ERROR] Could not import send_emergency_alert. Make sure send_alert.py is in the same folder.")
    def send_emergency_alert(*args, **kwargs):
        print("[DUMMY ALERT] Alert system disabled due to import failure.")

# --- PLACEHOLDER PATIENT DETAILS (FOR ALERTS) ---
PATIENT_ID = "P-7890-C"
LOCATION = "Room 401, Bed 1"
CONTACT_PERSON = "team-nurse" # Must match handle in send_alert.py

# --- CONFIGURATION (FINAL STABILITY ADJUSTMENTS) ---
SHAPE_PREDICTOR_PATH = "shape_predictor_68_face_landmarks.dat"
FRAME_RATE = 30 
EYE_AR_THRESH = 0.35

# Eye Command Durations 
# EMERGENCY: Hold eyes closed for 1.5 seconds to PRIME.
EMERGENCY_CLOSED_HOLD_FRAMES = FRAME_RATE * 1.5 
# FORWARD: Hold eyes open for 1.5 seconds to move forward.
FORWARD_OPEN_FRAMES = FRAME_RATE * 1.5      

# Head Action Thresholds (degrees from get_head_pose)
YAW_THRESH = 7.0    # Degrees for steering (Left/Right)
RESET_THRESH = 3.0  # Degrees to be near center before allowing a new action

# Debouncing & Timing
HEAD_ACTION_DELAY = 1.0 # Minimum delay between steering commands
FACE_TIMEOUT = 2.0  
INITIAL_DEBOUNCE_TIME = 3.0 
HEAD_LOCK_TIME = 1.0 

# Initialize Dlib Face Detector and Landmark Predictor
detector = dlib.get_frontal_face_detector()
try:
    predictor = dlib.shape_predictor(SHAPE_PREDICTOR_PATH)
except:
    print(f"[SETUP WARNING] {SHAPE_PREDICTOR_PATH} missing. Mode 1 will fail.")
    predictor = None

# Initialize TTS Engine (win32com)
try:
    speaker = wincl.Dispatch("SAPI.SpVoice")
    print("[TTS DEBUG] Using SAPI5 driver (win32com.client) for audio.")
except Exception as e:
    print(f"[TTS ERROR] Failed to initialize SAPI5 driver: {e}")
    speaker = None

# Eye landmark indices (dlib's 68 points)
(rStart, rEnd) = (36, 42) 
(lStart, lEnd) = (42, 48) 

# Globals used in vision loop
COUNTER = 0     
OPEN_COUNTER = 0
PRIMED_FOR_EMERGENCY = False 

LAST_HEAD_ACTION_TIME = time.time()
LAST_HEAD_ACTION = "CENTER"

# --- UTILITY FUNCTIONS ---
def speak(text):
    global speaker
    if speaker:
        print(f"[TTS Output] Speaking: \"{text}\"")
        try:
            speaker.Speak(text)
        except Exception as e:
            print(f"[TTS RUNTIME ERROR] Could not complete speech: {e}")
    else:
        print(f"[TTS DISABLED] Could not speak: \"{text}\"")

def euclidean_dist(ptA, ptB):
    return distance.euclidean(ptA, ptB)

def eye_aspect_ratio(eye):
    A = euclidean_dist(eye[1], eye[5])
    B = euclidean_dist(eye[2], eye[4])
    C = euclidean_dist(eye[0], eye[3])
    ear = (A + B) / (2.0 * C)
    return ear

def shape_to_np(shape, dtype="int"):
    coords = np.zeros((68, 2), dtype=dtype)
    for i in range(0, 68):
        coords[i] = (shape.part(i).x, shape.part(i).y)
    return coords

def get_head_pose(shape, frame):
    """Estimates the head pose and returns the (pitch, yaw) angles in degrees."""
    image_points = np.array([
        shape[30], shape[8], shape[36], shape[45], shape[48], shape[54]
    ], dtype="double")

    model_points = np.array([
        (0.0, 0.0, 0.0), (0.0, -330.0, -65.0), (-225.0, 170.0, -135.0), 
        (225.0, 170.0, -135.0), (-150.0, -150.0, -125.0), (150.0, -150.0, -125.0)
    ])

    (h, w) = frame.shape[:2]
    focal_length = w
    center = (w / 2, h / 2)
    camera_matrix = np.array([
        [focal_length, 0, center[0]],
        [0, focal_length, center[1]],
        [0, 0, 1]
    ], dtype="double")

    dist_coeffs = np.zeros((4, 1))

    (success, rotation_vector, translation_vector) = cv2.solvePnP(model_points, image_points, camera_matrix, dist_coeffs, flags=cv2.SOLVEPNP_ITERATIVE)
    (rot_mat, jacobian) = cv2.Rodrigues(rotation_vector)
    proj_matrix = np.hstack((rot_mat, translation_vector))
    (_, _, _, _, _, _, euler_angles) = cv2.decomposeProjectionMatrix(proj_matrix, camera_matrix)

    pitch = euler_angles[0, 0] # Rotation around X-axis (up/down tilt)
    yaw = euler_angles[1, 0]    # Rotation around Y-axis (left/right tilt)
    
    return pitch, yaw

# --- MODE 1: LIVE VISION CONTROL (AS ORIGINAL, STABLE) ---
def live_vision_control():
    global COUNTER, OPEN_COUNTER, PRIMED_FOR_EMERGENCY, LAST_HEAD_ACTION_TIME, LAST_HEAD_ACTION

    if predictor is None:
        speak("Vision control failed. Missing Dlib landmark data.")
        return

    # Print available actions horizontally (as requested)
    print("[--- MODE 1: LIVE VISION CONTROL ---]")
    print("Actions available:  [Open eyes 1.5s -> Forward]  [Close eyes 1.5s -> Emergency]  [Tilt left -> Left]  [Tilt right -> Right]  [No face 2s -> Exit]")
    speak("Vision control mode activated. Looking for face...")

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        speak("Error: Could not access webcam.")
        print("[VISION ERROR] Could not access webcam.")
        return

    # Reset globals for the new session
    COUNTER = 0
    OPEN_COUNTER = 0
    PRIMED_FOR_EMERGENCY = False 
    LAST_HEAD_ACTION_TIME = time.time()
    LAST_HEAD_ACTION = "CENTER"
    LAST_FACE_TIME = time.time() 
    start_time = time.time() # Used for initial debounce
    last_executed_command = "NONE"

    try:
        while True:
            ret, frame = cap.read()
            if not ret: break

            current_time = time.time()
            frame = cv2.flip(frame, 1)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            rects = detector(gray, 0)
            pitch = 0.0
            yaw = 0.0
            ear = 1.0 
            
            # Check Input Lock status
            is_debouncing = (current_time - start_time) < INITIAL_DEBOUNCE_TIME
            is_input_locked = (current_time - LAST_HEAD_ACTION_TIME) < HEAD_LOCK_TIME
            time_since_last_action = current_time - LAST_HEAD_ACTION_TIME

            # --- FACE DETECTION TIMEOUT CHECK ---
            if len(rects) == 0:
                if not is_debouncing and (current_time - LAST_FACE_TIME) > FACE_TIMEOUT:
                    speak("No face detected for two seconds. Exiting vision control.")
                    print("[TIMEOUT] No face detected for 2 seconds. Exiting vision control.")
                    break
                
                if not is_debouncing:
                    cv2.putText(frame, f"NO FACE DETECTED! Exit in {FACE_TIMEOUT - (current_time - LAST_FACE_TIME):.1f}s", (10, 470), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
            else:
                LAST_FACE_TIME = current_time

                if is_debouncing:
                    cv2.putText(frame, f"CALIBRATING... Controls Active in {INITIAL_DEBOUNCE_TIME - (current_time - start_time):.1f}s", (10, 470), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)
                
                for rect in rects:
                    shape = predictor(gray, rect)
                    shape = shape_to_np(shape)

                    x, y = rect.left(), rect.top()
                    w, h = rect.width(), rect.height()
                    cv2.rectangle(frame, (x, y), (x + w, y + h), (255, 0, 0), 2)

                    # --- BLINK DETECTION LOGIC ---
                    leftEye = shape[lStart:lEnd]
                    rightEye = shape[rStart:rEnd]
                    leftEAR = eye_aspect_ratio(leftEye)
                    rightEAR = eye_aspect_ratio(rightEye)
                    ear = (leftEAR + rightEAR) / 2.0
                    
                    leftEyeHull = cv2.convexHull(leftEye)
                    rightEyeHull = cv2.convexHull(rightEye)
                    cv2.drawContours(frame, [leftEyeHull], -1, (0, 255, 0), 1)
                    cv2.drawContours(frame, [rightEyeHull], -1, (0, 255, 0), 1)

                    # --- HEAD POSE LOGIC (PITCH & YAW) ---
                    pitch, yaw = get_head_pose(shape, frame)
                    current_head_action = "CENTER"
                    
                    # Only proceed with action detection and execution if NOT DEBOUNCING
                    if not is_debouncing:

                        # === EYE ACTION LOGIC (Emergency and Forward Movement) ===
                        
                        # 1. EYES ARE CLOSED (ear < EYE_AR_THRESH)
                        if ear < EYE_AR_THRESH:
                            OPEN_COUNTER = 0 # Reset open frames (for forward movement)
                            
                            # Increment counter for closed eyes
                            if COUNTER < EMERGENCY_CLOSED_HOLD_FRAMES:
                                COUNTER += 1 
                            
                            # If closed long enough, set the primer flag
                            if COUNTER >= EMERGENCY_CLOSED_HOLD_FRAMES:
                                PRIMED_FOR_EMERGENCY = True
                                # Visual feedback for priming
                                cv2.putText(frame, "EMERGENCY PRIMED! OPEN EYES TO ALERT!", (10, 210), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 165, 255), 2)

                        # 2. EYES ARE OPEN (ear >= EYE_AR_THRESH)
                        else:
                            # If eyes open after being primed, trigger the alert
                            if PRIMED_FOR_EMERGENCY and not is_input_locked:
                                output_text = "EMERGENCY ALERT! Calling the nurse for assistance now."
                                last_executed_command = "EMERGENCY_ALERT_TRIGGERED"
                                LAST_HEAD_ACTION_TIME = current_time
                                
                                print(f"[System Action] ROBOT EXECUTION: {last_executed_command} (Mode 1 - Logic: Closed 1.5s -> Open)")
                                speak(output_text)
                                send_emergency_alert(PATIENT_ID, LOCATION, CONTACT_PERSON, current_mode=1)
                                
                                # Reset both flags/counters immediately after execution
                                PRIMED_FOR_EMERGENCY = False
                                COUNTER = 0
                                
                            # Always reset closed counter and primer when eyes open
                            COUNTER = 0 
                            PRIMED_FOR_EMERGENCY = False
                            
                            if OPEN_COUNTER < FORWARD_OPEN_FRAMES:
                                OPEN_COUNTER += 1 # Counting open frames

                            # Move Forward Trigger (Open for 1.5s continuously)
                            if OPEN_COUNTER >= FORWARD_OPEN_FRAMES:
                                # Only execute if we are NOT currently locked from a recent action
                                if not is_input_locked:
                                    output_text = "Robot is moving forward."
                                    last_executed_command = "MOVE_FORWARD"
                                    LAST_HEAD_ACTION_TIME = current_time
                                    
                                    print(f"[System Action] ROBOT EXECUTION: {last_executed_command}")
                                    speak(output_text)
                                    OPEN_COUNTER = 0 


                        # === HEAD TILT LOGIC (Only runs if not locked by ANY action) ===
                        if not is_input_locked:
                            
                            # 1. User wants to move RIGHT (tilting right)
                            if yaw < -YAW_THRESH:
                                current_head_action = "MOVE RIGHT" 

                            # 2. User wants to move LEFT (tilting left)
                            elif yaw > YAW_THRESH:
                                current_head_action = "MOVE LEFT" 
                                
                            # 3. Check for Head Neutral 
                            is_neutral = (abs(yaw) <= RESET_THRESH) and (abs(pitch) <= RESET_THRESH)

                            # --- Debounce and Execute Head Action ---
                            if current_head_action != "CENTER" and time_since_last_action > HEAD_ACTION_DELAY:
                                LAST_HEAD_ACTION = current_head_action
                                LAST_HEAD_ACTION_TIME = current_time
                                last_executed_command = current_head_action.replace(' ', '_')

                                print(f"[Head Action] ROBOT EXECUTION: {last_executed_command}")
                                direction = current_head_action.split()[-1].lower()
                                speak(f"Robot is turning {direction}.")
                                    
                            # Force reset of LAST_HEAD_ACTION if the head is neutral
                            elif is_neutral:
                                LAST_HEAD_ACTION = "CENTER"
                        
                        else:
                            pass
                            
                        # Update status text based on lock
                        if is_input_locked:
                            status_text = f"STATUS: INPUT LOCKED ({HEAD_LOCK_TIME - (current_time - LAST_HEAD_ACTION_TIME):.1f}s)"
                            status_color = (0, 255, 255)
                        else:
                            status_text = "STATUS: Ready"
                            status_color = (0, 255, 0) 
                            if last_executed_command == "NONE" or (last_executed_command != "NONE" and time_since_last_action > HEAD_LOCK_TIME):
                                last_executed_command = "..."


            # Display the data on the frame
            cv2.putText(frame, f"EAR: {ear:.2f} (Threshold: {EYE_AR_THRESH})", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
            cv2.putText(frame, f"Closed Frames: {COUNTER} / {EMERGENCY_CLOSED_HOLD_FRAMES}", (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
            cv2.putText(frame, f"Primed: {PRIMED_FOR_EMERGENCY}", (280, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 165, 255), 2)
            cv2.putText(frame, f"Open Frames: {OPEN_COUNTER} / {FORWARD_OPEN_FRAMES}", (10, 90), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
            cv2.putText(frame, f"YAW (Left/Right): {yaw:.1f}", (10, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 0, 0), 2)
            cv2.putText(frame, f"Last Head Action: {LAST_HEAD_ACTION}", (10, 150), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 0, 0), 2)
            cv2.putText(frame, f"LAST EXECUTED CMD: {last_executed_command}", (10, 180), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
            
            if is_debouncing:
                cv2.putText(frame, f"CALIBRATING ({INITIAL_DEBOUNCE_TIME - (current_time - start_time):.1f}s)", (300, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
            else:
                cv2.putText(frame, status_text, (300, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, status_color, 2)

            cv2.imshow("Patient Vision Control (Press 'q' to exit)", frame)

            if cv2.waitKey(1) & 0xFF == ord('q'):
                break

    except Exception as e:
        print(f"[RUNTIME ERROR] An unexpected error occurred: {e}", file=sys.stderr)
        speak("Vision control encountered an unexpected error.")
    finally:
        cap.release()
        cv2.destroyAllWindows()
        speak("Exiting vision control mode.")

# --- MODE 2: VOICE COMMAND (UNCHANGED LOGIC) ---
def live_voice_command():
    recognizer = sr.Recognizer()
    mic = sr.Microphone()
    
    commands = ['forward', 'back', 'left', 'right', 'call nurse', 'stop', 'bring me a glass of water', 'exit']

    speak("Voice command mode activated.")
    print("[--- MODE 2: LIVE VOICE COMMAND SIMULATOR ---]")
    print(f"Available commands: {', '.join(commands[:-1])} (Say 'exit' to quit)")

    speech_map = {
        'forward': "Robot is moving forward.",
        'back': "Robot is moving backward.",
        'left': "Robot is turning left.",
        'right': "Robot is turning right.",
        'call nurse': "Calling the nurse now. Help is on the way.",
        'stop': "Robot has stopped.",
        'bring me a glass of water': "Water request acknowledged. Notifying nurse.", 
    }

    # Increased adjustment time to 7 seconds for better background noise filtering
    print("[Status] Adjusting for ambient noise (7 seconds)...")
    try:
        with mic as source:
            recognizer.adjust_for_ambient_noise(source, duration=7) 
        print("[Status] Calibration complete. Ready to listen.")
    except Exception as e:
        print(f"[MICROPHONE ERROR] Could not initialize microphone: {e}")
        speak("Microphone setup failed.")
        return

    while True:
        print("\n[Listening] Say a command now...")
        try:
            with mic as source:
                audio = recognizer.listen(source, timeout=5, phrase_time_limit=5)

            print("[Status] Recognizing...")
            user_text = recognizer.recognize_google(audio).lower()
            print(f"[Recognition] User said: {user_text}")

            if 'exit' in user_text:
                speak("Exiting voice command mode.")
                break

            valid_command = False
            for cmd, speech_output in speech_map.items():
                # Check for the water request specifically
                if 'water' in user_text and 'bring' in user_text:
                    cmd = 'bring me a glass of water'
                    speech_output = speech_map[cmd]
                    
                if cmd in user_text:
                    action = cmd.upper().replace(' ', '_')
                    print(f"[System Action] ROBOT EXECUTION: {action}")
                    speak(speech_output)
                    valid_command = True
                    
                    if cmd == 'call nurse':
                        print("[System Action] Sending Assistance Request (Mode 2) via Slack.")
                        send_emergency_alert(PATIENT_ID, LOCATION, CONTACT_PERSON, current_mode=2)
                    elif cmd == 'bring me a glass of water':
                        print("[System Action] Sending Water Request (Mode 4) via Slack.")
                        send_emergency_alert(PATIENT_ID, LOCATION, CONTACT_PERSON, current_mode=4)

                    break

            if not valid_command:
                speak("I did not recognize that command. Please try again.")

        except sr.WaitTimeoutError:
            print("[Timeout] No speech detected.")
        except sr.UnknownValueError:
            print("[Error] Could not understand audio. Try speaking clearly and closer to the microphone.")
            speak("I could not understand that. Please try again.")
        except sr.RequestError as e:
            print(f"[Recognition Error] Could not request results from service (Check internet/API key?); {e}")
            speak("Speech service service error. Please check your internet connection.")
        except Exception as e:
            print(f"[GENERIC ERROR] An unexpected error occurred: {e}")
            speak("An unexpected error occurred.")
            break

# --- MAIN MENU EXECUTION ---
def main_loop():
    speak("Smart Patient Assistance and Monitoring Initialized.")

    try:
        with open(SHAPE_PREDICTOR_PATH, 'rb'):
            pass 
    except FileNotFoundError:
        print(f"[SETUP WARNING] REQUIRED FILE '{SHAPE_PREDICTOR_PATH}' NOT FOUND. Mode 1 will likely fail.")
    except PermissionError:
        print(f"[SETUP WARNING] Permission denied for '{SHAPE_PREDICTOR_PATH}'. Run as Administrator or check folder permissions.")

    while True:
        print("\n" + "=" * 60)
        print("                   SMART PATIENT ASSISTANCE & MONITORING SIMULATOR                        ")
        print("=" * 60)
        print("Select Input Mode to Demonstrate:")
        # Update display timing for Vision Control
        print(f"1: LIVE Vision Control (Webcam Eye-Blink & Head Tilt - {EMERGENCY_CLOSED_HOLD_FRAMES/FRAME_RATE:.1f}s Prime, Open to Alert; {FORWARD_OPEN_FRAMES/FRAME_RATE:.1f}s Forward Hold)")
        print("2: LIVE Voice Command (Microphone Speech Recognition & TTS)")
        print("3: Exit Application")

        choice = input("Enter your choice (1-3): ")

        if choice == '1':
            live_vision_control()
        elif choice == '2':
            live_voice_command()
        elif choice == '3':
            speak("Simulator Exiting. Goodbye!")
            print("Simulator Exiting. Goodbye!")
            break
        else:
            print("Invalid choice. Please enter a number between 1 and 3.")
    
if __name__ == "__main__":
    main_loop()
