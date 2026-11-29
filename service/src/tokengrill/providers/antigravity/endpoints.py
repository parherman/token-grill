"""Request addresses of the Google Cloud Code APIs."""

# agy and the Antigravity app send their requests, and read their own quota, here. The production host
# cloudcode-pa reports the same account's Gemini models as unused.
CLOUDCODE_BASE_URL = "https://daily-cloudcode-pa.googleapis.com/v1internal"

GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
LOAD_CODE_ASSIST_URL = f"{CLOUDCODE_BASE_URL}:loadCodeAssist"
RETRIEVE_USER_QUOTA_SUMMARY_URL = f"{CLOUDCODE_BASE_URL}:retrieveUserQuotaSummary"
FETCH_AVAILABLE_MODELS_URL = f"{CLOUDCODE_BASE_URL}:fetchAvailableModels"
