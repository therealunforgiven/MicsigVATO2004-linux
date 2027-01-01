# Hantek 1008C

Beta device plugin for the Hantek 1008C. It adds the live USB input and the Hantek simulator. The Micsig VTO2004 path stays in the core app.

Choose it from **Tools → Input Source → Plugins → Hantek 1008C**.

A saved input that still says `Hantek 1008C (USB)` or `Hantek 1008C (Sim)` opens this plugin.

From a terminal:

```bash
python3 ui/main.py --list-plugins
python3 ui/main.py --source hantek-1008c
```
