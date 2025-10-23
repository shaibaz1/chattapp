import streamlit as st
import requests
import firebase_admin
from firebase_admin import credentials, firestore
from datetime import datetime
import json
import re
import os
import base64
from cryptography.fernet import Fernet

# ---------------------------
# 🔹 CONFIGURATION
# ---------------------------
API_KEY = "AIzaSyD90uUz1iDULfOWnhaqKhHF00rF5pVg7A4"


# Initialize encryption
def generate_encryption_key():
    try:
        return Fernet.generate_key()
    except:
        return b'default_key_32_bytes_long_1234'


ENCRYPTION_KEY = generate_encryption_key()
fernet = Fernet(ENCRYPTION_KEY)


# ---------------------------
# 🔹 FIREBASE SETUP
# ---------------------------
def setup_firebase():
    """Initialize Firebase securely"""
    firebase_config_json = os.getenv('FIREBASE_CONFIG')
    if firebase_config_json:
        try:
            firebase_config = json.loads(firebase_config_json)
            with open('serviceAccountKey.json', 'w') as f:
                json.dump(firebase_config, f)
        except Exception as e:
            st.error(f"Error loading Firebase config: {e}")
            return None
    elif os.getenv('FIREBASE_CONFIG_B64'):
        try:
            encoded_config = os.getenv('FIREBASE_CONFIG_B64')
            config_json = base64.b64decode(encoded_config).decode('utf-8')
            with open('serviceAccountKey.json', 'w') as f:
                f.write(config_json)
        except Exception as e:
            st.error(f"Error loading Firebase config: {e}")
            return None
    elif not os.path.exists('serviceAccountKey.json'):
        st.error("No Firebase configuration found. Please set up environment variables.")
        return None

    try:
        if not firebase_admin._apps:
            cred = credentials.Certificate("serviceAccountKey.json")
            firebase_admin.initialize_app(cred, {
                'storageBucket': 'your-project-id.appspot.com'
            })
        return firestore.client()
    except Exception as e:
        st.error(f"Firebase initialization error: {e}")
        return None


db = setup_firebase()


# ---------------------------
# 🔹 ENCRYPTION FUNCTIONS
# ---------------------------
def encrypt_message(message):
    try:
        return fernet.encrypt(message.encode()).decode()
    except:
        return message


def decrypt_message(encrypted_message):
    try:
        return fernet.decrypt(encrypted_message.encode()).decode()
    except:
        return encrypted_message


# ---------------------------
# 🔹 AUTHENTICATION
# ---------------------------
def signup(email, password, username):
    if not is_username_available(username):
        return {"error": {"message": "Username already taken"}}
    url = f"https://identitytoolkit.googleapis.com/v1/accounts:signUp?key={API_KEY}"
    payload = {"email": email, "password": password, "returnSecureToken": True}
    response = requests.post(url, json=payload)
    return response.json()


def login(email, password):
    url = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={API_KEY}"
    payload = {"email": email, "password": password, "returnSecureToken": True}
    response = requests.post(url, json=payload)
    return response.json()


def is_username_available(username):
    users_ref = db.collection("users")
    query = users_ref.where("username", "==", username).limit(1).stream()
    return len(list(query)) == 0


def save_user(email, user_id, username):
    db.collection("users").document(user_id).set({
        "email": email,
        "username": username,
        "contacts": [],
        "contact_requests": [],
        "created_at": datetime.utcnow(),
        "last_seen": datetime.utcnow(),
        "is_online": True
    })
    return username


def update_user_status(user_id, is_online=True):
    db.collection("users").document(user_id).update({
        "last_seen": datetime.utcnow(),
        "is_online": is_online
    })


def get_user_status(user_id):
    try:
        user_doc = db.collection("users").document(user_id).get()
        if user_doc.exists:
            user_data = user_doc.to_dict()
            last_seen = user_data.get("last_seen")
            is_online = user_data.get("is_online", False)
            if is_online and last_seen:
                time_diff = (datetime.utcnow() - last_seen).total_seconds()
                if time_diff > 300:  # 5 minutes timeout
                    update_user_status(user_id, False)
                    return "offline"
                return "online"
            return "offline"
        return "offline"
    except:
        return "offline"


# ---------------------------
# 🔹 CONTACT MANAGEMENT
# ---------------------------
def search_users(query, current_user_id):
    users_ref = db.collection("users")
    results = []

    email_query = users_ref.where("email", ">=", query).where("email", "<=", query + "\uf8ff").limit(10).stream()
    for doc in email_query:
        if doc.id != current_user_id:
            user_data = doc.to_dict()
            user_data["id"] = doc.id
            user_data["status"] = get_user_status(doc.id)
            results.append(user_data)

    username_query = users_ref.where("username", ">=", query).where("username", "<=", query + "\uf8ff").limit(
        10).stream()
    for doc in username_query:
        if doc.id != current_user_id and doc.id not in [r["id"] for r in results]:
            user_data = doc.to_dict()
            user_data["id"] = doc.id
            user_data["status"] = get_user_status(doc.id)
            results.append(user_data)

    return results


def send_contact_request(from_user_id, to_user_id):
    db.collection("users").document(to_user_id).update({
        "contact_requests": firestore.ArrayUnion([from_user_id])
    })


def accept_contact_request(current_user_id, requester_id):
    db.collection("users").document(current_user_id).update({
        "contacts": firestore.ArrayUnion([requester_id]),
        "contact_requests": firestore.ArrayRemove([requester_id])
    })
    db.collection("users").document(requester_id).update({
        "contacts": firestore.ArrayUnion([current_user_id])
    })


def reject_contact_request(current_user_id, requester_id):
    db.collection("users").document(current_user_id).update({
        "contact_requests": firestore.ArrayRemove([requester_id])
    })


def remove_contact(current_user_id, contact_id):
    db.collection("users").document(current_user_id).update({
        "contacts": firestore.ArrayRemove([contact_id])
    })
    db.collection("users").document(contact_id).update({
        "contacts": firestore.ArrayRemove([current_user_id])
    })


# ---------------------------
# 🔹 MESSAGING
# ---------------------------
def get_chat_id(user1_id, user2_id):
    return "_".join(sorted([user1_id, user2_id]))


def send_message(sender_id, receiver_id, message):
    chat_id = get_chat_id(sender_id, receiver_id)
    message_data = {
        "sender": sender_id,
        "text": encrypt_message(message),
        "timestamp": datetime.utcnow(),
        "read": False
    }
    db.collection("chats").document(chat_id).collection("messages").add(message_data)
    db.collection("chats").document(chat_id).set({
        "last_message": message,
        "last_message_time": datetime.utcnow(),
        "participants": [sender_id, receiver_id]
    }, merge=True)


def load_messages(user1_id, user2_id, limit=50):
    chat_id = get_chat_id(user1_id, user2_id)
    try:
        msgs = db.collection("chats").document(chat_id).collection("messages") \
            .order_by("timestamp") \
            .limit(limit).stream()

        messages = []
        for m in msgs:
            msg_data = m.to_dict()
            msg_data["id"] = m.id
            msg_data["text"] = decrypt_message(msg_data["text"])
            messages.append(msg_data)
        return messages
    except:
        return []


def mark_messages_as_read(chat_id, user_id):
    try:
        messages_ref = db.collection("chats").document(chat_id).collection("messages")
        unread_messages = messages_ref.where("sender", "!=", user_id).where("read", "==", False).stream()

        batch = db.batch()
        for msg in unread_messages:
            msg_ref = messages_ref.document(msg.id)
            batch.update(msg_ref, {"read": True})
        batch.commit()
    except:
        pass


def get_unread_count(chat_id, user_id):
    try:
        messages_ref = db.collection("chats").document(chat_id).collection("messages")
        unread_messages = messages_ref.where("sender", "!=", user_id).where("read", "==", False).stream()
        return len(list(unread_messages))
    except:
        return 0


# ---------------------------
# 🔹 UI CONFIGURATION
# ---------------------------
st.set_page_config(
    page_title="Professional Chat",
    page_icon="💼",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
    .main {
        background: #f5f7fa;
    }

    .stApp {
        background: #f5f7fa;
    }

    .chat-container {
        background: white;
        border-radius: 8px;
        padding: 20px;
        box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        max-height: 600px;
        overflow-y: auto;
    }

    .msg-sent {
        background: #0078d7;
        color: white;
        padding: 12px 16px;
        border-radius: 18px;
        margin: 8px 0;
        max-width: 70%;
        margin-left: auto;
        text-align: right;
    }

    .msg-recv {
        background: #e4e6eb;
        color: #1c1e21;
        padding: 12px 16px;
        border-radius: 18px;
        margin: 8px 0;
        max-width: 70%;
    }

    .msg-time {
        font-size: 0.75rem;
        opacity: 0.7;
        margin-top: 4px;
    }

    .contact-card {
        background: white;
        padding: 12px;
        border-radius: 8px;
        margin: 8px 0;
        border: 1px solid #e4e6eb;
        cursor: pointer;
        transition: all 0.2s;
    }

    .contact-card:hover {
        background: #f8f9fa;
        border-color: #0078d7;
    }

    .status-online {
        display: inline-block;
        width: 10px;
        height: 10px;
        background: #44b700;
        border-radius: 50%;
        margin-right: 8px;
    }

    .status-offline {
        display: inline-block;
        width: 10px;
        height: 10px;
        background: #8e8e93;
        border-radius: 50%;
        margin-right: 8px;
    }

    .header-section {
        background: white;
        padding: 16px;
        border-radius: 8px;
        margin-bottom: 20px;
        box-shadow: 0 2px 4px rgba(0,0,0,0.1);
    }

    .notification-badge {
        background: #ff3b30;
        color: white;
        border-radius: 10px;
        padding: 2px 8px;
        font-size: 0.75rem;
        margin-left: 8px;
    }

    .stButton > button {
        border-radius: 6px;
        border: none;
        font-weight: 500;
    }

    .stTextInput > div > div > input {
        border-radius: 6px;
    }
</style>
""", unsafe_allow_html=True)

# ---------------------------
# 🔹 SESSION STATE
# ---------------------------
if "user_id" not in st.session_state:
    st.session_state["user_id"] = None
if "email" not in st.session_state:
    st.session_state["email"] = None
if "username" not in st.session_state:
    st.session_state["username"] = None
if "login_success" not in st.session_state:
    st.session_state["login_success"] = False
if "selected_contact" not in st.session_state:
    st.session_state["selected_contact"] = None
if "active_tab" not in st.session_state:
    st.session_state["active_tab"] = "Messages"

# ---------------------------
# 🔹 LOGIN / SIGNUP
# ---------------------------
if not st.session_state["login_success"]:
    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        st.markdown('<div class="header-section">', unsafe_allow_html=True)
        st.title("💼 Professional Chat")
        st.markdown("Secure business communication platform")

        tab1, tab2 = st.tabs(["Login", "Sign Up"])

        with tab1:
            email = st.text_input("Email", key="login_email")
            password = st.text_input("Password", type="password", key="login_password")

            if st.button("Login", type="primary", use_container_width=True):
                if email and password:
                    result = login(email, password)
                    if "error" in result:
                        st.error(result["error"]["message"])
                    else:
                        user_id = result["localId"]
                        user_doc = db.collection("users").document(user_id).get()
                        if user_doc.exists:
                            user_data = user_doc.to_dict()
                            st.session_state.update({
                                "user_id": user_id,
                                "email": email,
                                "username": user_data["username"],
                                "login_success": True
                            })
                            update_user_status(user_id, True)
                            st.success("Login successful!")
                            st.rerun()
                else:
                    st.error("Please fill all fields")

        with tab2:
            email = st.text_input("Email", key="signup_email")
            username = st.text_input("Username", key="signup_username")
            password = st.text_input("Password", type="password", key="signup_password")
            confirm_password = st.text_input("Confirm Password", type="password", key="confirm_password")

            if st.button("Create Account", type="primary", use_container_width=True):
                if email and username and password and confirm_password:
                    if password != confirm_password:
                        st.error("Passwords don't match")
                    else:
                        result = signup(email, password, username)
                        if "error" in result:
                            st.error(result["error"]["message"])
                        else:
                            user_id = result["localId"]
                            save_user(email, user_id, username)
                            st.session_state.update({
                                "user_id": user_id,
                                "email": email,
                                "username": username,
                                "login_success": True
                            })
                            st.success("Account created successfully!")
                            st.rerun()
                else:
                    st.error("Please fill all fields")

        st.markdown('</div>', unsafe_allow_html=True)

# ---------------------------
# 🔹 MAIN APPLICATION
# ---------------------------
if st.session_state["login_success"]:
    user_id = st.session_state["user_id"]

    # Update user status
    update_user_status(user_id, True)

    # Get user data
    user_doc = db.collection("users").document(user_id).get()
    user_data = user_doc.to_dict() if user_doc.exists else {}

    # Header
    col1, col2, col3 = st.columns([2, 2, 1])
    with col1:
        st.markdown(f"### Welcome, {st.session_state['username']}")
    with col2:
        st.markdown("## 💼 Professional Chat")
    with col3:
        if st.button("Logout", use_container_width=True):
            update_user_status(user_id, False)
            for key in list(st.session_state.keys()):
                del st.session_state[key]
            st.rerun()

    st.divider()

    # Main layout
    col1, col2 = st.columns([1, 2])

    with col1:
        tabs = st.radio("", ["Messages", "Contacts", "Search"], horizontal=True, label_visibility="collapsed")
        st.session_state["active_tab"] = tabs

        st.markdown('<div class="chat-container">', unsafe_allow_html=True)

        if tabs == "Messages":
            st.subheader("Conversations")
            contacts = user_data.get("contacts", [])

            if not contacts:
                st.info("No conversations yet")
            else:
                for contact_id in contacts:
                    contact_doc = db.collection("users").document(contact_id).get()
                    if contact_doc.exists:
                        contact_data = contact_doc.to_dict()
                        contact_name = contact_data.get("username", "Unknown")
                        contact_status = get_user_status(contact_id)

                        chat_id = get_chat_id(user_id, contact_id)
                        unread_count = get_unread_count(chat_id, user_id)

                        status_class = "status-online" if contact_status == "online" else "status-offline"
                        badge = f'<span class="notification-badge">{unread_count}</span>' if unread_count > 0 else ""

                        if st.button(f"{contact_name}{badge}", key=f"contact_{contact_id}", use_container_width=True):
                            st.session_state["selected_contact"] = contact_id
                            mark_messages_as_read(chat_id, user_id)
                            st.rerun()

        elif tabs == "Contacts":
            st.subheader("Contact Requests")
            requests = user_data.get("contact_requests", [])

            if not requests:
                st.info("No pending requests")
            else:
                for req_id in requests:
                    req_doc = db.collection("users").document(req_id).get()
                    if req_doc.exists:
                        req_data = req_doc.to_dict()
                        req_name = req_data.get("username", "Unknown")

                        st.write(f"**{req_name}**")
                        col_a, col_b = st.columns(2)
                        if col_a.button("Accept", key=f"accept_{req_id}"):
                            accept_contact_request(user_id, req_id)
                            st.success(f"Added {req_name}")
                            st.rerun()
                        if col_b.button("Decline", key=f"decline_{req_id}"):
                            reject_contact_request(user_id, req_id)
                            st.rerun()

        elif tabs == "Search":
            st.subheader("Find Users")
            search_query = st.text_input("Search by username or email")

            if search_query:
                results = search_users(search_query, user_id)

                if not results:
                    st.info("No users found")
                else:
                    for user in results:
                        user_name = user.get("username", "Unknown")
                        user_email = user.get("email", "")

                        st.write(f"**{user_name}**")
                        st.caption(user_email)

                        if user["id"] in user_data.get("contacts", []):
                            st.button("Connected", key=f"connected_{user['id']}", disabled=True)
                        elif user["id"] in user_data.get("contact_requests", []):
                            st.button("Request Sent", key=f"sent_{user['id']}", disabled=True)
                        else:
                            if st.button("Send Request", key=f"add_{user['id']}"):
                                send_contact_request(user_id, user["id"])
                                st.success("Request sent")
                                st.rerun()

        st.markdown('</div>', unsafe_allow_html=True)

    with col2:
        if st.session_state["selected_contact"]:
            contact_id = st.session_state["selected_contact"]
            contact_doc = db.collection("users").document(contact_id).get()

            if contact_doc.exists:
                contact_data = contact_doc.to_dict()
                contact_name = contact_data.get("username", "Unknown")
                contact_status = get_user_status(contact_id)

                # Chat header
                col_a, col_b = st.columns([3, 1])
                with col_a:
                    status_class = "status-online" if contact_status == "online" else "status-offline"
                    st.markdown(f'<h3><span class="{status_class}"></span>{contact_name}</h3>', unsafe_allow_html=True)
                    st.caption(f"Status: {contact_status}")
                with col_b:
                    if st.button("❌ Close"):
                        st.session_state["selected_contact"] = None
                        st.rerun()

                st.divider()

                # Messages
                st.markdown('<div class="chat-container">', unsafe_allow_html=True)
                messages = load_messages(user_id, contact_id)

                if not messages:
                    st.info("No messages yet. Start the conversation!")
                else:
                    for msg in messages:
                        timestamp = msg["timestamp"].strftime("%H:%M")
                        message_class = "msg-sent" if msg["sender"] == user_id else "msg-recv"

                        st.markdown(f'''
                        <div class="{message_class}">
                            {msg["text"]}
                            <div class="msg-time">{timestamp}</div>
                        </div>
                        ''', unsafe_allow_html=True)

                st.markdown('</div>', unsafe_allow_html=True)

                # Message input
                col_a, col_b = st.columns([5, 1])
                with col_a:
                    new_message = st.text_input("Type a message...", key=f"msg_{contact_id}",
                                                label_visibility="collapsed")
                with col_b:
                    send_clicked = st.button("Send", use_container_width=True)

                if send_clicked and new_message.strip():
                    send_message(user_id, contact_id, new_message.strip())
                    st.rerun()

        else:
            st.markdown('<div class="chat-container" style="text-align: center; padding: 100px 20px;">',
                        unsafe_allow_html=True)
            st.markdown("### 💼 Professional Chat")
            st.markdown("Select a conversation to start messaging")

            st.markdown('</div>', unsafe_allow_html=True)
