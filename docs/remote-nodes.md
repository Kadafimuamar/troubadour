# Cross-Platform Remote Execution Nodes

Troubadour Remote Execution Nodes allow users to connect their own **Windows,
macOS, and Linux** machines directly to their Troubadour instance without SSH
setup, inbound firewall ports, or VPN configuration.

## Architecture Evaluation: Transport & Client Stack

We evaluated candidate stacks against Troubadour's existing architecture
(single self-hosted FastAPI/uvicorn Python server, zero cloud relays, Dockerized
build toolchains for optional native binaries):

| Dimension | Outbound Authenticated WebSocket RPC (`/ws/nodes`) | Custom gRPC / mTLS Port |
|---|---|---|
| Reverse proxies (nginx, Caddy, Cloudflare, Tailscale) | Works natively on the existing HTTP(S) port | Often needs extra port or HTTP/2 gRPC config |
| Multiplexing, streaming & cancellation | Multiplexed JSON-RPC (`rpc_call`, `rpc_stream`, `rpc_result`, `rpc_cancel`, `heartbeat`) over one outbound socket | Native, but heavier dependency footprint |
| Existing server fit | Native FastAPI WebSocket (`server/node_routes.py`, `server/node_broker.py`) | Adds new server runtime & protobuf toolchain |

**Transport decision:** **Outbound authenticated WebSocket multiplexed RPC**
over `/ws/nodes` (`wss://` in production with TLS verification).

| Dimension | Go Static Binary | Zero-Dependency Python Reference Daemon + Optional Prebuilt Binaries |
|---|---|---|
| Runtime dependencies | None (single static binary per OS/arch) | Stock Python 3.11+ (zero pip dependencies via stdlib RFC 6455 client `ws_proto.py`) |
| Self-hosted server distribution | Requires cross-compiling or shipping 5 platform binaries | Always works out-of-the-box on every self-hosted install; packager also transparently bundles operator-provided precompiled binaries from `TROUBADOUR_NODES_BIN_DIR/<platform>/` |
| End-to-end CI verification | Requires Go toolchain installed on every CI/dev host | Tested live end-to-end on every run (`tests/test_remote_nodes.py`) |

**Client decision:** Ship a **zero-dependency cross-platform Python node
daemon** (`nodes/troubadour_node/`) with native OS keystore and service
installers, served via an instance-branded signed packager
(`server/node_packages.py`) that also supports bundling signed native binaries
from `TROUBADOUR_NODES_BIN_DIR/<platform>/` without per-instance compilation.

## Instance-Branded Distribution & One-Time Enrollment

1. From **Settings → Nodes → Download Node**, the authenticated user selects
   their platform (`linux-x86_64`, `linux-arm64`, `macos-arm64`,
   `macos-x86_64`, `windows-x86_64`) and downloads `troubadour-node-<platform>.zip`.
2. The archive bundles `instance.json` containing **only** the canonical server
   endpoint (`server_url`), TLS verification flag, platform metadata, SHA-256
   file checksums, and an instance-signed HMAC-SHA256 manifest signature.
   **No user credentials, cookies, passwords, or device tokens are ever
   packaged.**
3. On first launch, the node calls `POST /api/nodes/enroll/start` to obtain a
   short-lived (10-minute), single-use pairing code and opens
   `<server>/#enroll=<CODE>` in the user's browser.
4. The user signs in through their normal Troubadour account flow (honoring
   configured auth/MFA/SSO) and clicks **Approve device**
   (`POST /api/nodes/enroll/approve`).
5. The node polls `POST /api/nodes/enroll/poll` once to collect a unique,
   revocable device token (`tbn_...`), stored strictly as `SHA-256` in SQLite
   (`nodes.token_hash`) and saved locally in the OS credential store
   (`macos-keychain` via `security`, `linux-secret-service` via `secret-tool`
   with `0600` XDG fallback, or Windows current-user private storage). The
   enrollment session is immediately marked consumed (`410 Gone` on replay).
6. Subsequent launches reconnect automatically with exponential backoff and
   heartbeats without repeating account login. Revoking a node in **Settings →
   Nodes** closes the socket immediately (`4001`) and rejects future
   connections until explicit re-enrollment.

## Security Model & Least Privilege

- **Least privilege by default:** newly paired nodes enable **only** `sysinfo`.
  `fs_read`, `fs_write`, `file_transfer`, `shell_readonly`, `shell`,
  `app_launch`, and `desktop` all default to `false` with `allowed_paths: []`.
- **Dual enforcement:** every operation is authorized server-side
  (`server/node_broker.py`) **and** re-checked node-side
  (`nodes/troubadour_node/handlers.py`) against the intersection of synced
  permissions and resolved canonical `allowed_paths`.
- **Unrestricted shell disclosure:** enabling `shell` permits arbitrary
  terminal commands that can bypass filesystem-level `allowed_paths`
  restrictions unless OS-enforced isolation is used. The UI displays an
  explicit warning whenever `shell` is enabled.
- **Desktop & OS permissions:** remote desktop commands never bypass macOS
  Screen Recording/Accessibility or Linux/Windows user-session permissions and
  explicitly report unavailable/unsupported capabilities.
- **Audit trail:** every connection, policy change, authorization refusal, and
  RPC call is persisted in `node_audit` (`GET /api/nodes/{id}/audit`).

### Sharing a screen with the model

Check the [platform tests and known gaps](desktop-acceptance.md)
before enabling a helper. Keep the test account separate from production.

In a live chat, `node.exec` with `desktop.screenshot` asks for permission
to send one screen image from the selected node to your configured model
provider. Close private windows before allowing it. A standing grant for
other node operations does not authorize sharing. A background job,
subagent or text-only chat cannot request a screen this way.

In **Settings → Nodes → Permissions & allowed paths**, **Share screen**
allows an approved capture. **Control screen** is a separate grant that
requires screen sharing and an active input helper. Existing view grants
never enable control. Turning off sharing cancels pending desktop requests
and clears both grants. Enabling sharing again restores only view access.

For an attended foreground session, set `TROUBADOUR_DESKTOP_PANEL=1` in
the node process environment before starting the usual launcher. Install
Tk for that Python interpreter. The window identifies the device and server
and shows the last screen request. Minimize it to refuse new screen requests.
**Pause** interrupts active work locally. **Resume** clears only that local
pause. **Stop node** or closing the panel ends the connection. Background
services do not open this window by default.

The node needs a working capture command. The chat
holds the desktop lease during capture. The broker checks the existing
10 MiB raw transfer boundary, PNG content, dimensions and session before
returning a frame. The vision encoder uses the same JPEG conversion as
sandbox images. Chat history records the node ID and native dimensions.
The model sees a separate image with an untrusted-content label. The frame
is absent from stored chat and audit results. Model responses may still
describe visible information.

### Attended Linux X11 sessions

Install Tk and, in the Python environment used by the launcher,
`python3 -m pip install mss==10.2.0 python-xlib==0.33`. Run the launcher
in the foreground as the logged-in user with `TROUBADOUR_DESKTOP_PANEL=1`.
The panel requires an active local X11 session that logind reports as
unlocked, with the same user and display. XTEST and MIT-SHM must be
available. A root process, remote session or XWayland cannot use this
helper. The node checks the session again before input and capture.

Choose a display listed by `env.list` when there are multiple outputs.
Each request asks for confirmation on the local screen, including the
follow-up capture for an action. Read the proposed coordinates or text.
Deny the request if the intended window has changed. Moving or restacking
a window can invalidate an observation. Pause or close the panel to stop.

X11 uses root pixels for both capture and input. Text entry supports
printable symbols mapped directly or with Shift on the active keyboard.
The focused window must fit on the selected display. The helper refuses
unmapped characters and leaves clipboard contents and keyboard maps alone.
It does not handle key combinations or drag gestures.

To exercise an isolated display, install Xvfb, xauth and the development
requirements, then run `python tests/desktop/test_attended_x11.py` as an
ordinary user. The fixture extracts a node package and uses HTTPS and WSS.
It substitutes the logind state and local yes/no responses. Test physical
lock transitions and real prompts separately on the intended desktop.

### Attended Wayland sessions

The experimental foreground panel uses the desktop portal when
`WAYLAND_DISPLAY` is set. Install the desktop's ScreenCast and RemoteDesktop
portal backend, PipeWire, GStreamer with pipewiresrc, videoconvert, pngenc
and appsink, and the Python GI bindings for Xdp and Gst. Run as the local
unlocked desktop user with the panel visible. Do not start a second
X11 helper through XWayland.

Choose `portal` as the display and pick one monitor locally. The node asks
for the pointer only when both grants allow control. If the portal lacks
RemoteDesktop, use view-only sharing. The node accepts a click in the
selected stream's logical coordinate space and requires a new view if
the stream changes. Keyboard input and nonuniform scaling are unsupported.

The helper keeps the portal session only in memory for further approved
clicks. It never saves a restore token. A new view asks for a fresh grant.
Pause, disconnect or change permissions to close the session. If the
compositor closes the session, request a new view. No persisted approval
is assumed across desktop implementations. Physical GNOME and KDE tests
are outstanding. The protocol tests use simulated grants and GStreamer
video test patterns.

### Attended Windows sessions

Run the Python launcher in the local console with
`TROUBADOUR_DESKTOP_PANEL=1`. Install Tk, Pillow and `dxcam==0.3.0` for
that interpreter. Choose the advertised DXGI output name. Each capture
and click needs local confirmation. The helper uses desktop duplication
and physical screen coordinates. It refuses Session 0, disconnected
sessions and non-default input desktops. A blocked or partial SendInput
request is unconfirmed. Do not elevate the node. Inspect the actual
screen before repeating an action.

This experimental backend supports clicks only. Restart the foreground
panel after changing adapters. The protocol checks use simulated Windows
calls. Hardware capture, lock transitions and integrity boundaries need
an interactive console test before deployment.

### Attended macOS sessions

Use macOS 14 or later with Tk, `pyobjc-framework-ScreenCaptureKit`
and `pyobjc-framework-ApplicationServices` installed for the node's
Python interpreter. Run the panel in the foreground under the logged-in
user. Grant Screen Recording to the application hosting the interpreter
in System Settings. Grant Accessibility separately only if clicks are
wanted. Restart the panel after changing permissions. Keep the same
signed host application and interpreter when updating.

Select the display ID from the node's advertised outputs. The helper
maps captured pixels to display points and submits locally confirmed
clicks through Quartz. It refuses capture if the console user changes
or the session reports a lock. Check the resulting frame. A posted
event does not guarantee that an application acted on it.

This experimental adapter has no separately signed native helper.
Physical Retina and external display behavior, privacy prompts and
permission retention after updates require interactive testing.

### Acting on an observed screen

With an interactive helper, select a display by passing its advertised
`display` name in `desktop.screenshot` parameters. A control-capable frame
includes a fresh `frame_id`. In the next response, request one
`desktop.input` action with this ID and either `action: "click"` plus
zero-based preview coordinates `x` and `y`, or `action: "type"` plus
`text`. The chat asks again before an action and its follow-up screenshot.
Typed text is visible in the chat tool request. Keep secrets out of it.

The helper returns a PNG with a `screen` object. Its `display` identifies
the selected display, `generation` identifies the display configuration,
`origin` gives signed logical offsets, and `scale` gives native pixels per
logical unit. Each `frame_id` is a new 32-digit lowercase hexadecimal ID.
The server maps preview coordinates using the actual JPEG and PNG sizes,
then applies scale and origin. The helper must verify the observation
before acting. The resulting screenshot must have a new ID on the same
display and configuration. If confirmation fails, inspect the current
screen before trying again. A reconnect, another chat taking control,
a policy update or a local interruption invalidates the prior observation.

## Unified Execution Environments & Project Scheduling

`agentcore/exec_env.py` exposes one common discovery and targeting surface for
both the managed Linux sandbox (`id="sandbox"`) and authorized remote nodes
(`id="node:<id>"`):

- `env.list` (`read`): lists the managed sandbox and every remote node owned by
  the current account with OS, architecture, live status (`online`, `paused`,
  `offline`, `revoked`), capabilities, permissions, and active leases.
- `node.exec` (`read` for ordinary reads, `write` for mutations and one-time approval for screen requests): targets a
  specific `node_id` explicitly.
- **Strict non-substitution:** if a targeted remote node is offline, paused,
  revoked, at capacity, or missing a permission, execution fails explicitly and
  **never** silently falls back to the managed sandbox or another node.
- **Leases & user interruption priority:** `NodeBroker.reserve_node` enforces
  per-node concurrency limits (`max_concurrent`) and **exclusive desktop
  leases**. Pressing `Ctrl+C` locally on the node (or clicking **Pause** /
  **Disconnect** / **Revoke** in Settings → Nodes) cancels in-flight commands
  and preempts active leases immediately.

## Optional Startup Service

- **Linux:** `./troubadour-node.sh --install-service` (installs
  `~/.config/systemd/user/troubadour-node.service`)
- **macOS:** `./troubadour-node.command --install-service` (installs
  `~/Library/LaunchAgents/org.troubadour.node.plist`)
- **Windows:** `.\troubadour-node.bat --install-service` (generates
  `install-troubadour-node-task.ps1` for per-user logon Scheduled Task)
- Pass `--uninstall-service` to remove startup persistence cleanly.
