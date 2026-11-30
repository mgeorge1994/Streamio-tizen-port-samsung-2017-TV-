# Home Assistant playback state and control

The Tizen widget cannot appear as a native `media_player` by itself: Tizen 3.0
does not expose AVPlay state from a signed web widget, and there is no
SmartThings registration for third-party widgets. YouTube works because it is a
first-party/cloud-connected app.

This port therefore uses the small bridge that already receives diagnostic logs:

- the TV **publishes** playback state to `POST /state`
- Home Assistant **reads** it from `GET /state`
- Home Assistant **writes** commands to `POST /command`
- the TV polls `GET /command` once per second and reacts

No UI/CSS is changed and the stream server stays on `127.0.0.1:11470`.

## Bridge endpoints

The bridge runs on the dev/LAN machine at `192.168.0.136:8877`:

- `GET  /state` — latest playback state as JSON (polled by HA)
- `POST /state` — called by the TV when state changes / position moves
- `POST /command` — queue a command for the TV (called by HA)
- `GET  /command` — consumed by the TV, returns one queued command or `{"cmd":"","ts":0}`
- `GET  /log` — full diagnostic log
- `GET  /health` — `ok`

Example `/state` response:

```json
{
  "app": "stremio-native",
  "state": "playing",
  "title": "Supernatural — S01E07 • Hook Man",
  "stream": "Supernatural S01E07 Hook Man [1080p x265 10bit Joy].mkv",
  "hash": "8f635f...",
  "fileIdx": 10,
  "type": "torrent",
  "mediaType": "series",
  "mediaId": "tt0156984/1/7",
  "position": 612.4,
  "duration": 2438.6,
  "bufferedPct": 100,
  "lastCommand": {"cmd": "play", "ts": 1764163200000},
  "received": "2026-11-26T15:10:00.000000+00:00"
}
```

States: `loading`, `buffering`, `playing`, `paused`, `error`, `ended`, `idle`.

The bridge also mirrors the latest state to:

`/private/var/folders/38/1wf8qrc966b70tt8gk33qfk00000gn/T/opencode/tv-state.json`

## Home Assistant: read state

HA polls the bridge, so no token is needed for reading. Add to
`configuration.yaml`:

```yaml
rest:
  - resource: http://192.168.0.136:8877/state
    scan_interval: 2
    sensor:
      - name: "Stremio State"
        value_template: "{{ value_json.state }}"
      - name: "Stremio Title"
        value_template: "{{ value_json.title }}"
      - name: "Stremio Stream"
        value_template: "{{ value_json.stream }}"
      - name: "Stremio Position"
        value_template: "{{ value_json.position }}"
        unit_of_measurement: "s"
      - name: "Stremio Duration"
        value_template: "{{ value_json.duration }}"
        unit_of_measurement: "s"
      - name: "Stremio Buffered"
        value_template: "{{ value_json.bufferedPct }}"
        unit_of_measurement: "%"
      - name: "Stremio Hash"
        value_template: "{{ value_json.hash }}"

binary_sensor:
  - platform: template
    sensors:
      stremio_playing:
        friendly_name: "Stremio playing"
        value_template: "{{ is_state('sensor.stremio_state', 'playing') }}"
      stremio_paused:
        friendly_name: "Stremio paused"
        value_template: "{{ is_state('sensor.stremio_state', 'paused') }}"
```

## Home Assistant: send commands

Add `rest_command:` commands and call them from automations, scripts or dashboard
buttons:

```yaml
rest_command:
  stremio_play:
    url: http://192.168.0.136:8877/command
    method: POST
    headers:
      Content-Type: application/json
    payload: '{"cmd":"play"}'

  stremio_pause:
    url: http://192.168.0.136:8877/command
    method: POST
    headers:
      Content-Type: application/json
    payload: '{"cmd":"pause"}'

  stremio_toggle:
    url: http://192.168.0.136:8877/command
    method: POST
    headers:
      Content-Type: application/json
    payload: '{"cmd":"toggle"}'

  stremio_back_10:
    url: http://192.168.0.136:8877/command
    method: POST
    headers:
      Content-Type: application/json
    payload: '{"cmd":"jump","value":-10}'

  stremio_forward_10:
    url: http://192.168.0.136:8877/command
    method: POST
    headers:
      Content-Type: application/json
    payload: '{"cmd":"jump","value":10}'

  stremio_stop:
    url: http://192.168.0.136:8877/command
    method: POST
    headers:
      Content-Type: application/json
    payload: '{"cmd":"stop"}'
```

Supported commands:

| `cmd` | `value` | Effect |
| --- | --- | --- |
| `play` | — | Start/resume playback |
| `pause` | — | Pause playback |
| `toggle` / `play_pause` | — | Same as the TV Play/Pause key |
| `seek` / `position` | seconds | Jump to an absolute time |
| `jump` / `seek_relative` | seconds | Jump relative to current time |
| `stop` / `back` | — | Close the player (same as Back) |
| `mute` | — | Toggle mute |
| `volume` | delta | Change volume, e.g. `0.1` / `-0.1` |

Commands are consumed once by the TV. Latency is at most about one second. If
several commands are posted before the next poll, the newest one wins. Every
executed command appears in `tv-live.log` as `ha-command`.

### Optional command token

To stop other LAN devices from controlling the TV, set a token when deploying:

```bash
HA_COMMAND_TOKEN=mysecret TV_IP=192.168.0.235 bash tools/deploy.sh
```

Then add the header to each `rest_command`:

```yaml
    headers:
      Content-Type: application/json
      X-Token: mysecret
```

If HA runs in Docker on the same machine, `host.docker.internal:8877` may be
needed instead of `192.168.0.136:8877`.

The bridge is restarted automatically by `tools/deploy.sh`.
