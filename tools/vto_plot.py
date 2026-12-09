#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Clean plots of a Micsig VTO2004 / VATO2004 capture.

Reads a sigrok .sr file (from tools/vto2sr.py) or raw EP6 frames and draws
each channel as faint raw samples with a median line on a quiet background.
The title is the measured frequency and peak-to-peak voltage.

    python3 tools/vto_plot.py ~/cal.sr -o ~/cal.png
    python3 tools/vto_plot.py /tmp/frames/frame_00.bin -o ~/frame.png
    python3 tools/vto_plot.py --live ~/Downloads/vato.apk tools/init_steps_1v.json -o ~/live.png

Needs Python packages numpy and matplotlib:
    sudo apt install python3-numpy python3-matplotlib
"""

import argparse
import glob
import os
import queue
import sys
import threading
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from vto_frame import (  # noqa: E402
    FRAME_SIZE, channels, header, sample_to_volts,
)

# Soft raw colour, then the darker (or, on a dark background, lighter) median.
LIGHT_CHANNELS = (
    ("#D4B15A", "#2C2824"),
    ("#6AAFA6", "#1E3F3C"),
    ("#D9897A", "#5C2E28"),
    ("#7E97C9", "#24344F"),
)
DARK_CHANNELS = (
    ("#C6A35A", "#F0D48A"),
    ("#5E9E96", "#B7E0DA"),
    ("#C48476", "#F0C2B6"),
    ("#738BB8", "#C5D4EE"),
)


def parse_rate(text):
    text = str(text).strip()
    for suffix, mult in (("MHz", 1e6), ("kHz", 1e3), ("Hz", 1),
                         ("M", 1e6), ("k", 1e3)):
        if text.endswith(suffix):
            return float(text[:-len(suffix)].strip()) * mult
    return float(text)


def parse_vdivs(text):
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) == 1:
        parts = parts * 4
    if len(parts) != 4:
        raise argparse.ArgumentTypeError(
            "need one V/div or four comma-separated values")
    return [float(p) for p in parts]


def median_smooth(samples, window):
    """Odd-window median. Edges are padded with the end samples."""
    import numpy as np

    y = np.asarray(samples, dtype=np.float64)
    window = int(window)
    if window % 2 == 0:
        window += 1
    if window < 3 or y.size < window:
        return y.copy()
    pad = window // 2
    padded = np.pad(y, pad, mode="edge")
    out = np.empty_like(y)
    chunk = 8192
    view = np.lib.stride_tricks.sliding_window_view
    for start in range(0, y.size, chunk):
        stop = min(start + chunk, y.size)
        block = padded[start:stop + window - 1]
        out[start:stop] = np.median(view(block, window), axis=1)
    return out


def measure(samples, sample_hz):
    """Return (frequency_hz or None, volts_peak_to_peak) of a smoothed trace."""
    import numpy as np

    y = np.asarray(samples, dtype=np.float64)
    if y.size == 0 or not sample_hz:
        return None, None
    vpp = float(np.max(y) - np.min(y))
    if y.size < 8 or vpp <= 0:
        return None, vpp
    low = float(np.percentile(y, 10))
    high = float(np.percentile(y, 90))
    if high - low <= 0:
        return None, vpp
    mid = 0.5 * (low + high)
    above = y > mid
    rises = np.flatnonzero(~above[:-1] & above[1:])
    falls = np.flatnonzero(above[:-1] & ~above[1:])
    # One polarity is enough for a full period. A 2 ms record of a 1 kHz
    # square that starts high has two falling edges and only one rising edge.
    period = _edge_period(rises, sample_hz)
    if period is None:
        period = _edge_period(falls, sample_hz)
    if period is None:
        return None, vpp
    return 1.0 / period, vpp


def _edge_period(edges, sample_hz):
    import numpy as np

    if edges.size < 2:
        return None
    periods = np.diff(edges.astype(np.float64)) / float(sample_hz)
    period = float(np.median(periods))
    if period <= 0:
        return None
    return period


def fmt_freq(hz):
    if hz is None:
        return None
    if hz >= 1e6:
        return "%.3f MHz" % (hz / 1e6)
    if hz >= 1e3:
        return "%.3f kHz" % (hz / 1e3)
    if hz >= 1:
        return "%.2f Hz" % hz
    return "%.3f Hz" % hz


def fmt_vpp(volts):
    if volts is None:
        return "—"
    mag = abs(volts)
    if mag >= 1:
        return "%.2f V p-p" % volts
    if mag >= 0.001:
        return "%.3f V p-p" % volts
    return "%.1f µV p-p" % (volts * 1e6)


def fmt_title(name, freq_hz, vpp):
    freq = fmt_freq(freq_hz)
    volts = fmt_vpp(vpp)
    if freq:
        return "%s    %s    %s" % (name, freq, volts)
    return "%s    %s" % (name, volts)


def time_axis(n, sample_hz):
    """Sample times scaled so the axis numbers stay small, plus the unit name."""
    import numpy as np

    if n <= 0 or not sample_hz:
        return np.zeros(n), "s"
    span = (n - 1) / float(sample_hz) if n > 1 else 1.0 / float(sample_hz)
    if span < 2e-6:
        scale, unit = 1e9, "ns"
    elif span < 2e-3:
        scale, unit = 1e6, "µs"
    elif span < 2.0:
        scale, unit = 1e3, "ms"
    else:
        scale, unit = 1.0, "s"
    t = np.arange(n, dtype=np.float64) / float(sample_hz) * scale
    return t, unit


def load_sr(path):
    """Return (list of (name, float array), sample_hz) from a .sr zip."""
    import numpy as np

    with zipfile.ZipFile(path) as zf:
        meta = zf.read("metadata").decode("utf-8", errors="replace")
        names_in_zip = zf.namelist()
        sample_hz = None
        analog_names = {}
        for line in meta.splitlines():
            if "=" not in line or line.startswith("["):
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if key == "samplerate":
                sample_hz = parse_rate(value)
            elif key.startswith("analog") and key[6:].isdigit():
                analog_names[int(key[6:])] = value
        if not sample_hz:
            raise ValueError("session metadata has no samplerate")
        traces = []
        for index in sorted(analog_names):
            chunks = _analog_chunks(names_in_zip, index)
            if not chunks:
                continue
            parts = [np.frombuffer(zf.read(name), dtype="<f4") for name in chunks]
            traces.append((analog_names[index], np.concatenate(parts)))
    if not traces:
        raise ValueError("no analog channels in %s" % path)
    return traces, sample_hz


def _analog_chunks(names, index):
    prefix = "analog-1-%d" % index
    numbered = []
    plain = []
    for name in names:
        if name == prefix:
            plain.append(name)
        elif name.startswith(prefix + "-"):
            tail = name[len(prefix) + 1:]
            if tail.isdigit():
                numbered.append((int(tail), name))
    if numbered:
        return [name for _, name in sorted(numbered)]
    return plain


def frame_paths(path):
    if os.path.isdir(path):
        found = sorted(glob.glob(os.path.join(path, "frame_*.bin")))
        if not found:
            raise ValueError("no frame_*.bin files in %s" % path)
        return found
    return [path]


def load_raw(path, vdivs, probe, sample_hz, frame_index=None, max_frames=8):
    """Raw EP6 frames to (list of (name, volts array), sample_hz)."""
    import numpy as np

    paths = frame_paths(path)
    if frame_index is not None:
        if frame_index < 0 or frame_index >= len(paths):
            raise ValueError("frame %d is outside 0..%d" %
                             (frame_index, len(paths) - 1))
        paths = [paths[frame_index]]
    else:
        paths = paths[:max_frames]
    columns = None
    names = None
    for filepath in paths:
        with open(filepath, "rb") as fh:
            buf = fh.read()
        if len(buf) != FRAME_SIZE:
            raise ValueError("%s is %d bytes, not a %d-byte frame" %
                             (filepath, len(buf), FRAME_SIZE))
        info = header(buf)
        slots = channels(buf, info)
        if columns is None:
            names = ["CH%d" % (i + 1) for i in range(len(slots))]
            columns = [[] for _ in slots]
        if len(slots) != len(columns):
            raise ValueError("%s has %d channels, expected %d" %
                             (filepath, len(slots), len(columns)))
        for i, samples in enumerate(slots):
            vdiv = vdivs[i] if i < len(vdivs) else vdivs[-1]
            columns[i].extend(sample_to_volts(s, vdiv, probe) for s in samples)
    traces = [(name, np.asarray(col, dtype=np.float64))
              for name, col in zip(names, columns)]
    return traces, sample_hz


def trim_traces(traces, max_samples):
    if not max_samples or max_samples <= 0:
        return traces
    return [(name, values[:max_samples]) for name, values in traces]


def _prepare_fig(fig, n, plt):
    if fig is not None and len(fig.axes) == n:
        for ax in fig.axes:
            ax.clear()
        return fig
    if fig is not None:
        plt.close(fig)
    fig, _axes = plt.subplots(n, 1, sharex=True, figsize=(10.2, 3.15 * n),
                              squeeze=False)
    fig.subplots_adjust(hspace=0.42, left=0.09, right=0.985, top=0.90, bottom=0.12)
    return fig


def draw(traces, sample_hz, out_path=None, dark=False, median=201, fig=None):
    """Draw traces. Returns the matplotlib figure. Saves a PNG if out_path is set."""
    import matplotlib.pyplot as plt

    theme_bg = "#2E2E2C" if dark else "#FFFFFF"
    theme_fg = "#E7E3DB" if dark else "#2C2C2C"
    theme_grid = "#3C3C39" if dark else "#E6E6E6"
    theme_spine = "#4A4A46" if dark else "#D0D0D0"
    theme_zero = "#454542" if dark else "#E4E4E4"
    palette = DARK_CHANNELS if dark else LIGHT_CHANNELS
    raw_alpha = 0.42 if dark else 0.38

    fig = _prepare_fig(fig, len(traces), plt)
    fig.patch.set_facecolor(theme_bg)
    span_n = max(len(values) for _, values in traces)
    _t, unit = time_axis(span_n, sample_hz)
    for i, (name, values) in enumerate(traces):
        ax = fig.axes[i]
        t, _unit = time_axis(len(values), sample_hz)
        smooth = median_smooth(values, median)
        freq, vpp = measure(smooth, sample_hz)
        raw_c, line_c = palette[i % len(palette)]
        ax.plot(t, values, color=raw_c, alpha=raw_alpha, lw=0.8,
                label="raw samples", rasterized=True, zorder=2)
        ax.plot(t, smooth, color=line_c, lw=1.15,
                label="median(%d)" % int(median), zorder=3)
        ax.axhline(0, color=theme_zero, lw=0.6, zorder=1)
        ax.set_facecolor(theme_bg)
        ax.set_title(fmt_title(name, freq, vpp), color=theme_fg, loc="left",
                     fontsize=12, pad=8)
        ax.set_ylabel("V", color=theme_fg)
        ax.tick_params(colors=theme_fg, labelsize=9)
        ax.grid(True, color=theme_grid, lw=0.6, zorder=0)
        for spine in ax.spines.values():
            spine.set_color(theme_spine)
        legend = ax.legend(frameon=False, fontsize=8, loc="upper right")
        for text in legend.get_texts():
            text.set_color(theme_fg)
        ax.margins(x=0)
    fig.axes[-1].set_xlabel("Time (%s)" % unit, color=theme_fg)
    if out_path:
        fig.savefig(out_path, dpi=140, facecolor=fig.get_facecolor())
    return fig


def render_file(path, out_path, vdivs, probe, sample_hz, frame_index,
                max_samples, dark, median):
    if path.lower().endswith(".sr"):
        traces, rate = load_sr(path)
    else:
        traces, rate = load_raw(path, vdivs, probe, sample_hz,
                                frame_index=frame_index)
    traces = trim_traces(traces, max_samples)
    # Agg is selected by the caller before pyplot import when not interactive.
    import matplotlib.pyplot as plt
    fig = draw(traces, rate, out_path=out_path, dark=dark, median=median)
    plt.close(fig)
    print("wrote %s" % out_path)


def live_capture(bitstream, steps, nframes, out_path, vdivs, probe, sample_hz,
                 max_samples, dark, median):
    import matplotlib
    import numpy as np
    from vto_usb import capture_frames

    interactive = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    if not interactive:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    frames = queue.Queue()
    stop = threading.Event()
    holder = {"error": None}

    def on_frame(buf, index):
        frames.put((buf, index))

    def worker():
        try:
            capture_frames(bitstream, steps, nframes, on_frame=on_frame,
                           stop_event=stop)
        except Exception as exc:
            holder["error"] = exc
        finally:
            frames.put(None)

    threading.Thread(target=worker, daemon=True).start()
    if not interactive:
        print("No display. Saving %s as frames arrive." % out_path)
    else:
        plt.ion()
    fig = None
    try:
        while True:
            try:
                item = frames.get(timeout=0.2)
            except queue.Empty:
                if interactive:
                    plt.pause(0.05)
                if holder["error"] is not None and frames.empty():
                    break
                continue
            if item is None:
                break
            buf, index = item
            info = header(buf)
            slots = channels(buf, info)
            names = ["CH%d" % (i + 1) for i in range(len(slots))]
            traces = []
            for i, samples in enumerate(slots):
                vdiv = vdivs[i] if i < len(vdivs) else vdivs[-1]
                volts = np.asarray(
                    [sample_to_volts(s, vdiv, probe) for s in samples],
                    dtype=np.float64)
                traces.append((names[i], volts))
            traces = trim_traces(traces, max_samples)
            if fig is None:
                fig = draw(traces, sample_hz, out_path=out_path, dark=dark,
                           median=median)
            else:
                draw(traces, sample_hz, out_path=out_path, dark=dark,
                     median=median, fig=fig)
            print("frame %d -> %s" % (index, out_path), flush=True)
            if interactive:
                fig.canvas.draw_idle()
                plt.pause(0.05)
    except KeyboardInterrupt:
        print("stopping")
    finally:
        stop.set()
    if holder["error"] is not None:
        raise holder["error"]
    if interactive and fig is not None:
        plt.ioff()
        plt.show()


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="*",
                    help=".sr file, raw frame .bin, directory of frame_*.bin, "
                         "or with --live: APK-or-bitstream and init steps")
    ap.add_argument("-o", "--output", default="vto.png", help="PNG to write")
    ap.add_argument("--dark", action="store_true",
                    help="warm dark background instead of white")
    ap.add_argument("--median", type=int, default=201,
                    help="median window in samples (default 201, odd)")
    ap.add_argument("--samples", type=int, default=100000,
                    help="plot at most this many samples (0 = all)")
    ap.add_argument("--frame", type=int, default=None,
                    help="raw capture only: plot this frame index")
    ap.add_argument("--vdiv", type=parse_vdivs, default=parse_vdivs("1,5,5,5"),
                    help="raw frames: V/div for CH1..CH4 (default 1,5,5,5)")
    ap.add_argument("--probe", type=float, default=10.0,
                    help="raw frames: probe factor (default 10)")
    ap.add_argument("--samplerate", type=parse_rate, default=50e6,
                    help="raw frames: sample rate of the int16 stream "
                         "(default 50 MHz, the decimated 500k-depth frame)")
    ap.add_argument("--live", action="store_true",
                    help="capture from the scope and refresh the plot")
    ap.add_argument("-n", "--frames", type=int, default=0,
                    help="with --live, stop after this many frames (0 = until Ctrl-C)")
    args = ap.parse_args(argv)

    if args.median < 1:
        ap.error("median window must be at least 1")
    if args.probe <= 0:
        ap.error("probe factor must be positive")

    if args.live:
        if len(args.inputs) != 2:
            ap.error("--live needs BITSTREAM and STEPS, for example:\n"
                     "  tools/vto_plot.py --live ~/Downloads/vato.apk "
                     "tools/init_steps_1v.json -o live.png")
        live_capture(args.inputs[0], args.inputs[1], args.frames, args.output,
                     args.vdiv, args.probe, args.samplerate, args.samples,
                     args.dark, args.median)
        return 0

    if len(args.inputs) != 1:
        ap.error("give one .sr file, one .bin frame, or a directory of frames")
    import matplotlib
    matplotlib.use("Agg")
    render_file(args.inputs[0], args.output, args.vdiv, args.probe,
                args.samplerate, args.frame, args.samples, args.dark,
                args.median)
    return 0


if __name__ == "__main__":
    sys.exit(main())
