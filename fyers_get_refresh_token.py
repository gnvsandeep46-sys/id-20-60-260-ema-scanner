"""
Get a FYERS REFRESH token (valid ~15 days) for the GitHub secret FYERS_REFRESH_TOKEN.
Step 1: fill CLIENT_ID, SECRET_KEY, REDIRECT_URI (same FYERS app as in GitHub) and run -> prints a login URL.
Step 2: log in, copy the auth_code from the redirected URL, paste into AUTH_CODE, run again.
It prints the refresh token on its own line - paste ONLY that line into the secret (not the access token).
Works in a Databricks cell or locally. Do NOT commit this file after filling in your keys.
"""
from fyers_apiv3 import fyersModel

CLIENT_ID = ""        # full App ID, e.g. ABCD1234-100
SECRET_KEY = ""
REDIRECT_URI = ""     # exactly as registered in the FYERS app
AUTH_CODE = ""        # leave empty on the first run

session = fyersModel.SessionModel(client_id=CLIENT_ID, secret_key=SECRET_KEY, redirect_uri=REDIRECT_URI,
                                  response_type="code", grant_type="authorization_code")
if not AUTH_CODE:
    print("Open this URL, log in, then copy auth_code from the redirected URL:\n")
    print(session.generate_authcode())
else:
    session.set_token(AUTH_CODE)
    resp = session.generate_token()
    if resp.get("refresh_token"):
        print("Paste ONLY the line below into the GitHub secret FYERS_REFRESH_TOKEN:\n")
        print(resp["refresh_token"])
    else:
        print("Failed (no refresh_token in the response):", {k: v for k, v in resp.items() if "token" not in k})
