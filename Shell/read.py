import time
import requests
import os
import json

# Don't steal my credentials, they won't do you any good and don't protect sensitive info

API_KEY = "AIzaSyBvzC9frVRFFlqqVy7DpsHgJZ4vRzLBhhQ"
DATABASE_URL = "https://rm-shell-con-default-rtdb.firebaseio.com"

EMAIL = "kratnamvsb@gmail.com"
PASSWORD = r"R|.V(x\<95*3yJaQ0SQ^;ta-z/v&SnIP>onB{~_@d<7X,&v#!7"


class FirebaseAuth:
    def __init__(self):
        self.id_token = None
        self.refresh_token = None
        self.expires_at = 0

    def sign_in(self):
        url = (
            f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={API_KEY}"
        )

        response = requests.post(
            url,
            json={
                "email": EMAIL,
                "password": PASSWORD,
                "returnSecureToken": True
            },
            timeout=15
        )
        response.raise_for_status()

        data = response.json()
        self.id_token = data["idToken"]
        self.refresh_token = data["refreshToken"]
        self.expires_at = time.monotonic() + int(data["expiresIn"])

    def refresh(self):
        url = "https://securetoken.googleapis.com/v1/token"

        response = requests.post(
            url,
            data={
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token
            },
            timeout=15
        )
        response.raise_for_status()

        data = response.json()
        self.id_token = data["id_token"]
        self.refresh_token = data["refresh_token"]
        self.expires_at = time.monotonic() + int(data["expires_in"])

    def get_token(self):
        if self.id_token is None:
            self.sign_in()
        elif time.monotonic() >= self.expires_at - 300:
            self.refresh()

        return self.id_token


auth = FirebaseAuth()


def poll(callback):
    token = auth.get_token()

    response = requests.get(
        f"{DATABASE_URL}/commands.json",
        params={"auth": token},
        timeout=15
    )
    response.raise_for_status()

    data = response.json()

    if data is None:
        return

    # Get the single command
    uid, command = next(iter(data.items()))

    # Delete before execution to prevent replay if the script restarts
    del_response = requests.delete(
        f"{DATABASE_URL}/commands/{uid}.json",
        params={"auth": token},
        timeout=15
    )
    del_response.raise_for_status()

    callback(command)
