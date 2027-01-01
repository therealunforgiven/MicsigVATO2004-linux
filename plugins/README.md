# Local plugins

These plugins live in this repository for now. A separate plugins repository is a later decision.

The core finds each folder that has a `plugin.toml` manifest. The manifest includes the author so credits can be shown. Plugins read the capture the core gives them. They do not open the scope, do not use the network, and do not load code from the internet.

Turn plugins on in **Plugins → Manage Plugins…**. Enabled plugins can add a toolbar button through **Customize Toolbar**. Those buttons stay off the toolbar by default.

## Included plugins

| Folder | What it does |
|---|---|
| `arduino-bench-verifier` | Checks a capture against the Arduino Nano bench signals: 1 kHz 5 V square on D6, and GM 58X crank near 966.67 Hz on D4. |
| `can-bus` | Decodes classic CAN 2.0A/B, measures CAN levels, adds a CAN-H minus CAN-L math preset, and mask-tests a good bit. CAN-FD is future work. |
| `battery-starting-charging` | Guided battery, cranking, and charging test from post voltage and clamp current. |
| `hantek-1008c` | Beta Hantek 1008C input, including the Hantek simulator. Choose it under Tools → Input Source → Plugins. |

No telemetry. No network loading of plugins.
