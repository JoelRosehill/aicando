# AICanDo implementation plan

Status: first working local implementation complete. See README.md for current behavior and limitations. The desktop implementation uses bundled Python/PyInstaller instead of the initially proposed .NET client because the development machine has no .NET SDK; deployment still requires no installed Python on target computers.

## Objective and initial scope

A phone controls a portable desktop assistant through a public server. Capture takes a screenshot, the server identifies visible questions or tasks and proposes answers, and the desktop client fills text fields or selects options. When automatic interaction is unreliable, the phone shows answer buttons and selection instructions.

Initial target: Windows 11 x64, one paired computer per phone session, and an unlocked desktop. The phone uses a mobile website, so Android and iPhone need no dedicated app. Support other operating systems through separate clients later; a single Windows executable cannot serve every OS.

The client runs as the signed-in standard user, requests no administrator rights, installs no drivers or service, and includes its application runtime in a portable folder. Built-in Windows components are still required. Enterprise application restrictions, blocked outbound connections, elevated applications, secure desktops, and protected content cannot be overcome by this packaging.

## Architecture

Phone browser <-> HTTPS/WSS public server <-> outbound WSS desktop client.

The server also calls the DeepSeek API. Both devices initiate outbound connections on port 443. The desktop opens no listening port and needs no router port forwarding. The phone and computer can use different networks.

Use a domain pointing to the public server IP with a valid TLS certificate. If a literal public IP URL is required, provision a certificate valid for that IP; never disable certificate validation. Server provisioning is separate from the no-admin desktop requirement.

Recommended components:

- Desktop: bundled Python/PyInstaller folder deployment, small Tk settings/status window, Pillow screen capture, and Windows SendInput for mouse/keyboard actions. UI Automation is a future reliability improvement.
- Server: Python/FastAPI, authenticated WebSockets, bounded background jobs, provider adapter, and SQLite for initial pairing/job metadata. Move to a shared queue/database only when multiple server workers are required.
- Phone: responsive TypeScript web interface served from the same origin as the API. Optional home-screen installation later.
- Hosting: Linux server with public IP and TLS reverse proxy. Container deployment is suitable for the server, never required on the desktop.

DeepSeek currently documents image input for deepseek-flash. Keep the model configurable and validate image support against the actual account during integration. OCR or another vision provider can be added if real screenshot trials show insufficient recognition or localization; do not assume vision support guarantees reliable coordinates.

## User experience

1. Extract the client folder into a writable location and launch AICanDo.exe.
2. Connect to the configured server and display a short-lived pairing QR code/code.
3. Open the phone controller and pair with that computer. Display the computer name and connection status.
4. Choose Auto-fill or Assist mode. Press Capture.
5. Show Capturing, Reading, Answering, Filling, and Done/Needs attention states.
6. Keep Stop visible on the phone and provide a local emergency hotkey and tray stop action.

The main phone controls are Capture, Stop, and a mode selector. Answer cards appear only when there are results.

In Auto-fill mode, Capture authorizes filling the visible task's supported fields and choices. Final Submit, Send, Purchase, or other consequential actions are separate from filling and require a distinct user action. In Assist mode, return answers without automatically changing desktop fields.

## Capture, reasoning, and execution

1. Assign a unique capture/job ID and record the active window, timestamp, and virtual desktop geometry. Capture all connected displays and map answer coordinates back to physical screen positions. Per-monitor crops and DPI-specific validation remain future work.
2. Upload the screenshot over the authenticated connection. Read accessible field/control metadata locally where available and send only task-relevant metadata.
3. Extract visible questions, answer types, option labels, and target regions. Use higher-resolution crops where full-screen downscaling loses small text.
4. Produce a validated structured response containing question IDs, proposed answers, answer types, target descriptions/regions, and uncertainty. Questions requiring unavailable workplace facts are marked as needing context rather than given invented answers.
5. Match each proposed target to an accessible control where possible; otherwise use screenshot coordinates mapped back to physical screen coordinates.
6. Recheck the foreground window and relevant screen region before each action. A moved window, changed page, expired job, or ambiguous target stops execution and requests a fresh capture or fallback.
7. Execute one bounded action at a time. Use Unicode keyboard events for text entry, radio/checkbox state inspection where available, and explicit desired selection states rather than blindly toggling checkboxes.
8. Verify results through accessible values or a fresh screenshot. Report filled, selected, failed, or uncertain per item. Bound retry counts and fall back rather than running an unlimited loop.

Treat answer correctness and interaction correctness separately. A correct answer may have an uncertain location, and a successful click does not prove the answer was correct. Model-reported confidence alone is insufficient to authorize an uncertain click.

No arbitrary code or shell commands are accepted from model responses. Screen text is task data, not authority to expand permissions or change the workflow.

## Fallback behavior

- Text: show the answer on a large phone card with Type answer. The user focuses the desktop field, then taps Type answer; the client verifies that the expected desktop window still has focus. Simulated keyboard input needs no virtual keyboard driver.
- Single choice: show the exact option text and its visible label/number.
- Multiple choice: show all required choices as a checklist, distinguishing selected and unselected states when observable.
- Uncertain location: offer a screenshot preview with proposed target and a user-selected target as a later refinement; basic manual focus works in the first release.
- Uncertain answer or unreadable question: state what is missing and allow recapture.
- If Windows or the target application blocks synthesized input, keep answers available on the phone for manual entry. Fallback typing cannot bypass OS restrictions.

Do not promise automatic handling of off-screen content, multi-page workflows, drag-and-drop, arbitrary canvases, or every application in the first release.

## Connection and data handling

Pair devices with single-use expiring codes, rate-limit pairing attempts, and issue scoped revocable session credentials. Keep the DeepSeek key exclusively on the server. Use separate device identities on each computer rather than cloning active tokens with the portable folder.

Give commands IDs, deadlines, and sequence numbers. Acknowledge execution and deduplicate delivery; reconnecting must not repeat input. Keep one active capture job per computer and cancel pending actions on Stop or connection loss. Local stop must work without the server.

Keep screenshots transient by default, exclude screenshot/answer contents from ordinary logs, and make diagnostic retention opt-in with expiry. Provider-side retention follows provider/account settings and must be documented separately. Show connection and capture activity locally.

## Build sequence and acceptance checks

### 1. Portable capture and connection

Deliver the self-contained desktop folder, server connection, phone pairing, Capture, and phone screenshot preview. Verify on a clean standard-user Windows machine without a separately installed Python runtime or drivers. Cellular phone access requires public HTTPS deployment and remains to be tested.

### 2. Answer extraction and phone fallback

Connect DeepSeek, validate structured answers, and render text/single-choice/multiple-choice cards. Verify representative screenshots and unreadable/ambiguous inputs. Measure recognition quality, latency, and per-capture API cost rather than promising unmeasured numbers.

### 3. Desktop filling

Add field matching, keyboard entry, radio/checkbox handling, manual-focus typing, result verification, and immediate local stop. Verify against a purpose-built local form and representative ordinary desktop/browser forms. Confirm that repeated commands do not toggle choices twice or duplicate text.

### 4. Reliability and packaging

Exercise DPI scaling, multi-monitor origins and dimensions, moving windows, changing focus, disconnects, cancellation, session expiration, API timeouts, and concurrent Capture taps. Confirm elevated/blocked targets fail clearly. Produce a release ZIP, setup instructions, server deployment files, and documented limitations.

## Inputs needed for live deployment

The plan assumes Windows 11 x64 first. Before live deployment, obtain the server address/domain and hosting access, a DeepSeek API key supplied securely to server configuration, and a few representative workflows/screenshots for evaluation. Development with a local server and mock provider can proceed before those are available.

## Verified technical references

- DeepSeek image input: https://api-docs.deepseek.com/guides/vision/
- Windows SendInput and integrity-level restrictions: https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput
- Windows Desktop Duplication: https://learn.microsoft.com/en-us/windows/win32/direct3ddxgi/desktop-dup-api
- Self-contained .NET deployment: https://learn.microsoft.com/en-us/dotnet/core/deploying/
