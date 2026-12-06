# AgriGuardian manual test plan

Run `scripts\preflight.py --models` first; every item should be PASS (warnings are allowed). Then start with `scripts\start_local.ps1`. Record pass/fail and the analysis or request ID for anything that fails.

## 1. Accounts and access
- [ ] Sign up with email, confirm the email, sign in. The sidebar shows your name/email and **Sign out**.
- [ ] Reload the page while signed in: the workspace loads (no endless "Loading").
- [ ] Sign out: you return to the sign-in page and none of your farms or analyses remain on screen.
- [ ] (If enabled) Google sign-in and phone OTP sign-in complete and land in the workspace.
- [ ] Second account: create a farm in account A; account B cannot see or open it (try its URL/ID too).
- [ ] Promote one account to admin in SQL (`docs/SETUP.md`); the Admin menu appears only for that account.

## 2. Farms, fields, crop cycles
- [ ] Create a farm. Create a field with a boundary (lon,lat points): area is computed and shown with "(from boundary)".
- [ ] Invalid boundary (self-crossing, out-of-range, fewer than 3 points) is rejected with a clear message.
- [ ] Create a crop cycle; growth stages match the chosen crop. Harvest date before sowing date is rejected.
- [ ] Archive a field, toggle **Show archived**, restore it. Archived fields cannot receive new crop cycles or analyses.

## 3. Image analysis
- [ ] Upload a real crop photo for a field and crop cycle: progress shows uploading → queued → complete.
- [ ] Result shows Health Gate status and confidence, the condition or an explicit abstention, top-3 scores labelled "uncalibrated, not a diagnosis", model name/version/device and latency.
- [ ] If the Crop Validator is enabled: a photo of a different crop than the crop cycle shows the crop-check warning.
- [ ] Non-image file, GIF, file over 10 MB: rejected with a message, nothing queued.
- [ ] History lists the analysis; follow-up upload links to it; feedback can be submitted once (second attempt says it was already submitted).
- [ ] Stop the API mid-analysis, restart it with the worker running: the job completes or is marked failed (never stuck, never a made-up result).

## 4. Records and notifications
- [ ] Record an action (try "Chemical application": safety guidance appears before saving) and an outcome for it.
- [ ] Farm memory shows the analysis, action and outcome in time order.
- [ ] Notifications appear for completed analyses and for reviewed feedback; marking read clears the dot.

## 5. Admin
- [ ] Model registry: Health Gate V2 and Condition V2.1 AVAILABLE with offline test scores labelled "Not production accuracy"; blocked models show their reason.
- [ ] Review a feedback item (confirm or correct); the farmer gets a notification.
- [ ] Monitoring shows request counts; drift and verified performance say "unavailable" (correct until reviewed labels exist).

## 6. Not expected to work yet
Weather and satellite readings (no provider configured), training jobs from the admin page, and the planned models marked BLOCKED_NO_DATA.
