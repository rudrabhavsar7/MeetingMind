# MeetingMind Capture (Chrome extension)

Captures a Google Meet tab and your microphone and sends the audio to your MeetingMind server. It is not
in the Chrome Web Store, so you build it and load it unpacked.

## Install

Needs Node.js 22 and Chrome 116 or newer.

```bash
cd apps/extension
npm ci
npm run build
```

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Choose **Load unpacked** and select `apps/extension/dist`.
3. Open the MeetingMind side panel from the extension's icon.
4. In its settings, set the server address followed by `/api/v1`, for example `http://localhost/api/v1`,
   and allow the permission Chrome asks for. A remote server must use HTTPS.
5. Choose **Connect to MeetingMind** and sign in.

After pulling new code, run `npm run build` again and press the reload arrow on the extension's card.
Changing the server address disconnects you from the old server.
