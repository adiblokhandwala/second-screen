#!/usr/bin/python3
"""Use an Android tablet as a real second monitor over USB (GNOME or Plasma on Wayland, NVIDIA encoder).

Virtual monitor -> PipeWire -> NVENC -> WebSocket -> adb reverse -> Chrome (WebCodecs)
Listens on 127.0.0.1 only; each run uses a fresh random token.
"""
import argparse, ctypes, json, os, secrets, shutil, signal, struct, subprocess, sys, threading, time
from urllib.parse import parse_qs
import gi
gi.require_version('Gst', '1.0')
gi.require_version('Soup', '3.0')
from gi.repository import Gio, GLib, Gst, Soup

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--size', default='2560x1600')
ap.add_argument('--scale', type=float, help='display scale for the tablet, e.g. 1.5 (default: as you left it)')
ap.add_argument('--fps', type=int, default=90)
ap.add_argument('--bitrate', type=int, default=80, help='Mbit/s (default 80)')
ap.add_argument('--codec', choices=['h264', 'h265'], default='h264')
ap.add_argument('--touch', action='store_true', help='let the tablet touch screen / S Pen control this PC')
ap.add_argument('--stats', action='store_true', help='show fps and delay')
ap.add_argument('--port', type=int, default=8790)
ap.add_argument('--no-adb', action='store_true', help='just print the URL')
A = ap.parse_args()
W, H = map(int, A.size.split('x'))
TOKEN = secrets.token_urlsafe(24)
ORIGIN = f'http://localhost:{A.port}'
URL = f'{ORIGIN}/#{TOKEN}'
MAX_INFLIGHT = max(6, A.fps // 8)      # ~125 ms behind -> drop and resync
SC, RD = 'org.gnome.Mutter.ScreenCast', 'org.gnome.Mutter.RemoteDesktop'
DC, DCP = 'org.gnome.Mutter.DisplayConfig', '/org/gnome/Mutter/DisplayConfig'

PAGE = r'''<!doctype html><meta charset=utf-8><title>Second screen</title>
<meta name=viewport content="width=device-width,initial-scale=1,user-scalable=no">
<style>html,body,#v{margin:0;height:100%;background:#000;overflow:hidden;touch-action:none;user-select:none}
#v>*{position:absolute;inset:0;width:100vw;height:100vh;object-fit:contain;display:block;touch-action:none}
#m{position:fixed;inset:0;display:grid;place-items:center;color:#fff;font:24px system-ui;background:#000a}
#s{position:fixed;left:8px;top:8px;color:#0f0;background:#000a;font:14px monospace;padding:4px}
[hidden]{display:none!important}</style>
<div id=v></div><div id=m>Connecting…</div><div id=s hidden></div><script>
const C=__CFG__,$=i=>document.getElementById(i),v=$('v'),m=$('m'),s=$('s');
s.hidden=!C.stats;
const tall=matchMedia('(orientation:portrait)');
let ws,dec,q=[],nd=0,np=0,nr=0,lock,err='',R=null,mode='';
function el(t){const e=document.createElement(t);if(t=='canvas'){e.width=C.w;e.height=C.h}v.replaceChildren(e);return e}
const RS={
 '2d'(){const g=el('canvas').getContext('2d',{alpha:false,desynchronized:true});return f=>{g.drawImage(f,0,0,C.w,C.h);f.close()}},
 video(){const e=el('video'),t=new MediaStreamTrackGenerator({kind:'video'}),w=t.writable.getWriter();e.muted=true;e.playsInline=true;e.autoplay=true;e.disablePictureInPicture=true;
  e.srcObject=new MediaStream([t]);e.play().catch(()=>{});let last=0;
  const cb=(_,i)=>{np+=last?i.presentedFrames-last:1;last=i.presentedFrames;e.requestVideoFrameCallback(cb)};e.requestVideoFrameCallback(cb);
  const push=f=>{const x=new VideoFrame(f,{timestamp:Math.round(performance.now()*1000)});f.close();w.write(x).catch(()=>{})};push.direct=true;return push}
};
function setMode(x){try{R=RS[x]();mode=x}catch(e){send({err:x+': '+e.message});R=RS['2d']();mode='2d'}}
const send=o=>{if(ws&&ws.readyState==1)ws.send(JSON.stringify(o))};
function msg(t){m.textContent=t;m.hidden=!t}
function ready(){msg(document.fullscreenElement?'':'Tap for full screen')}
// Canvas fallback, with a one-frame cushion: two frames landing in one refresh are shown one after the other, not dropped.
function draw(){nr++;while(q.length>2)q.shift().close();if(q.length){R(q.shift());np++}requestAnimationFrame(draw)}
// The video layer reaches 90 fps on a Tab S9 FE+; painting 2560x1600 to a canvas stalls near 60-75.
setMode('video');if(C.stats||!R.direct)requestAnimationFrame(draw);
function codec(d){if(C.codec=='h265')return 'hev1.1.6.L156.B0';
 for(let i=0;i<d.length-6;i++)if(d[i]==0&&d[i+1]==0&&d[i+2]==1&&(d[i+3]&31)==7)
  return 'avc1.'+[d[i+4],d[i+5],d[i+6]].map(x=>x.toString(16).padStart(2,'0')).join('');return 'avc1.640034'}
function mk(d){if(dec&&dec.state!='closed')dec.close();
 dec=new VideoDecoder({output(f){nd++;send({a:f.timestamp});if(R.direct)R(f);else q.push(f)},
  error(e){err=e.message;msg('Decoder error: '+err);send({err});ws.close()}});
 dec.configure({codec:codec(d),codedWidth:C.w,codedHeight:C.h,optimizeForLatency:true,hardwareAcceleration:C.sw?'no-preference':'prefer-hardware'})}
function connect(){if(!window.VideoDecoder)return msg('This browser has no WebCodecs. Use an up-to-date Chrome.');
 const t=location.hash.slice(1);let live=false;
 ws=new WebSocket('ws://'+location.host+'/ws?t='+t+'&p='+ +tall.matches);ws.binaryType='arraybuffer';
 ws.onmessage=e=>{if(typeof e.data=='string'){const o=JSON.parse(e.data);C.w=o.w;C.h=o.h;if(dec&&dec.state!='closed')dec.close();dec=null;if(mode!='video')setMode(mode);return}
  const v=new DataView(e.data),key=v.getUint8(0)==1,n=v.getUint32(4,true),d=new Uint8Array(e.data,8);
  if(key&&(!dec||dec.state!='configured'))mk(d);
  if(!dec||dec.state!='configured')return;
  if(!live){if(!key)return;live=true;err='';ready()}
  dec.decode(new EncodedVideoChunk({type:key?'key':'delta',timestamp:n,data:d}))};
 ws.onclose=()=>{if(dec&&dec.state!='closed')dec.close();dec=null;msg(err?'Decoder error: '+err:'Waiting for the PC…');setTimeout(connect,1500)}}
tall.addEventListener('change',()=>send({portrait:tall.matches}));
async function wake(){try{lock=await navigator.wakeLock.request('screen')}catch(e){}}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)wake()});
document.addEventListener('fullscreenchange',ready);
m.onclick=async()=>{wake();try{await document.documentElement.requestFullscreen({navigationUI:'hide'})}catch(e){}ready()};
let last=performance.now();setInterval(()=>{const n=performance.now(),k=1000/(n-last);last=n;
 const o={mode,panel:Math.round(nr*k),decoded:Math.round(nd*k),shown:Math.round(np*k)};nr=nd=np=0;
 if(C.stats){s.textContent=`panel ${o.panel}Hz  decoded ${o.decoded}  shown ${o.shown}  ${mode} ${C.w}x${C.h}  ${innerWidth*devicePixelRatio|0}x${innerHeight*devicePixelRatio|0}`;send({stats:o})}},1000);
if(C.touch){const slots=new Map();
 const xy=e=>{const r=v.getBoundingClientRect(),k=Math.min(r.width/C.w,r.height/C.h);
  return[Math.max(0,Math.min(C.w-1,(e.clientX-(r.width-C.w*k)/2)/k)),Math.max(0,Math.min(C.h-1,(e.clientY-(r.height-C.h*k)/2)/k))]};
 const h=t=>e=>{e.preventDefault();const[x,y]=xy(e);
  if(e.pointerType!='touch')return send({p:t,x,y,b:e.button==2||e.buttons&2?273:272});
  if(t=='d'){let i=0;while([...slots.values()].includes(i))i++;slots.set(e.pointerId,i)}
  if(!slots.has(e.pointerId))return;send({t,i:slots.get(e.pointerId),x,y});if(t=='u')slots.delete(e.pointerId)};
 v.onpointerdown=h('d');v.onpointermove=h('m');v.onpointerup=v.onpointercancel=h('u');v.oncontextmenu=e=>e.preventDefault()}
connect();
</script>'''


def shape(portrait): return (min(W, H), max(W, H)) if portrait else (max(W, H), min(W, H))


LAYOUTS = os.path.join(GLib.get_user_config_dir(), 'tabscreen.json')    # where you put the tablet, per set of monitors


def log(*a):
    try: print(time.strftime('%H:%M:%S'), *a, flush=True)
    except OSError: pass               # the terminal window was closed; still clean up properly


def die(why):
    if shutil.which('notify-send'): subprocess.run(['notify-send', '-a', 'Tablet Screen', 'Tablet Screen', why])
    sys.exit(why)


def load_layouts():
    try:
        with open(LAYOUTS) as f: return json.load(f)
    except (OSError, ValueError): return {}


class Screen:
    """One virtual monitor plus its encoder. Exists only while a tablet is connected."""
    def __init__(self, size, on_frame, on_size, on_fail):
        self.w, self.h = size
        self.on_frame, self.on_size, self.on_fail = on_frame, on_size, on_fail
        self.node = self.checking = self.keep_scale = None
        self.gen = self.retries = 0
        self.fresh = True
        self.scale = 1.0
        self.arranging = self.saver = None
        self.pipe = self.rd = self.sub = None
        self.down = {}
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        props = {}
        if A.touch:
            self.rd = self.call(RD, '/org/gnome/Mutter/RemoteDesktop', RD, 'CreateSession')[0]
            sid = self.call(RD, self.rd, 'org.freedesktop.DBus.Properties', 'Get',
                            GLib.Variant('(ss)', (RD + '.Session', 'SessionId')))[0]
            props['remote-desktop-session-id'] = GLib.Variant('s', sid)
        self.sc = self.call(SC, '/org/gnome/Mutter/ScreenCast', SC, 'CreateSession', GLib.Variant('(a{sv})', (props,)))[0]
        self.stream = self.call(SC, self.sc, SC + '.Session', 'RecordVirtual', GLib.Variant('(a{sv})', ({
            'cursor-mode': GLib.Variant('u', 1), 'is-platform': GLib.Variant('b', True)},)))[0]
        self.sub = self.bus.signal_subscribe(SC, SC + '.Stream', 'PipeWireStreamAdded', self.stream, None, 0,
                                             lambda *a: self.play(a[5].unpack()[0]))
        self.dcsub = self.bus.signal_subscribe(DC, DC, 'MonitorsChanged', DCP, None, 0, self.changed)
        self.dog = GLib.timeout_add(250, self.watchdog)
        if self.rd:
            self.call(RD, self.rd, RD + '.Session', 'Start')
        else: self.call(SC, self.sc, SC + '.Session', 'Start')

    def call(self, name, path, iface, method, args=None):
        return self.bus.call_sync(name, path, iface, method, args, None, 0, 5000, None).unpack()

    def source(self, node):
        # Convert to NV12 on the GPU that composited the frame; downloading raw BGRx caps out near 27 fps.
        return (f'pipewiresrc path={node} keepalive-time=100 do-timestamp=true '
                f'! video/x-raw(memory:DMABuf),format=DMA_DRM,width={self.w},height={self.h},framerate=0/1,max-framerate={A.fps}/1 ')

    def broken(self, why): self.on_fail(why)

    def play(self, node):
        x = A.codec
        self.node, self.last = node, time.monotonic() + 2.5      # extra time for the encoder to start
        self.gen += 1
        self.pipe = Gst.parse_launch(
            # No queue here: moving GL buffers to another thread drops it to ~30 fps.
            self.source(node) +
            f'! glupload ! glcolorconvert ! video/x-raw(memory:GLMemory),format=NV12,colorimetry=bt709 ! gldownload '
            f'! video/x-raw,format=NV12 ! capssetter caps=video/x-raw,framerate={A.fps}/1 '
            f'! nv{x}enc name=enc bitrate={A.bitrate * 1000} rc-mode=cbr zerolatency=true bframes=0 gop-size=-1 '
            f'preset=p3 tune=ultra-low-latency vbv-buffer-size={A.bitrate * 1000 * 2 // A.fps} '
            f'! {x}parse config-interval=-1 ! video/x-{x},stream-format=byte-stream,alignment=au '
            f'! appsink name=out emit-signals=true sync=false max-buffers=8')
        self.out = self.pipe.get_by_name('out')
        self.out.connect('new-sample', self.sample, self.gen)
        b = self.pipe.get_bus(); b.add_signal_watch()
        b.connect('message::error', lambda _, m: self.broken(m.parse_error()[0].message))
        self.pipe.set_state(Gst.State.PLAYING)

    def stop_pipe(self):
        if self.pipe:
            self.pipe.get_bus().remove_signal_watch()
            self.pipe.set_state(Gst.State.NULL)
            self.pipe = None

    def reopen(self, size=None):
        """Reconnect to the same monitor, optionally with a new shape. Windows on it stay put."""
        if size and size != (self.w, self.h):
            m = self.monitor()
            self.keep_scale = m and m[2]
            self.w, self.h = size
            log(f'Monitor shape: {self.w}x{self.h}')
        self.stop_pipe()
        self.on_size(self.w, self.h)
        self.play(self.node)

    def watchdog(self):
        # GNOME stops feeding the stream after any change in Settings > Displays. keepalive-time
        # guarantees ~10 fps on a still screen, so silence means the stream has to be reopened.
        if self.pipe and time.monotonic() - self.last > 0.7:
            self.retries += 1
            if self.retries > 8: self.on_fail('The desktop stopped sending video'); return True
            self.reopen()
        return True

    def monitor(self):
        for l in self.call(DC, DCP, DC, 'GetCurrentState')[2]:
            if any(k[1] == 'MetaVendor' for k in l[5]): return l

    def changed(self, *_):
        if self.checking: GLib.source_remove(self.checking)
        self.checking = GLib.timeout_add(350, self.check)
        if self.saver: GLib.source_remove(self.saver)
        self.saver = GLib.timeout_add(3000, self.save_layout)      # once things have settled

    def check(self):
        """Turn a rotation picked in Settings into a real change of shape: GNOME crops rotated virtual monitors."""
        self.checking = None
        m = self.monitor()
        if not m or not self.node: return False
        self.scale = m[2]
        fresh, self.fresh = self.fresh, False
        turned = m[3] % 2 == 1
        if fresh and self.rd: GLib.timeout_add(1000, self.first_touch)
        if turned and not fresh:
            log('Rotation changed in Settings')
            self.reopen((self.h, self.w))
        if fresh or turned or self.keep_scale:
            scale = (fresh and A.scale) or self.keep_scale or m[2]
            self.keep_scale = None
            if self.arranging: GLib.source_remove(self.arranging)
            self.arranging = GLib.timeout_add(350, self.arrange, scale, not (fresh and A.scale))
        return False

    def state(self):
        serial, mons, logs, _ = self.call(DC, DCP, DC, 'GetCurrentState')
        mode = {m[0][0]: x for m in mons for x in m[1] if x[6].get('is-current')}
        # GNOME numbers virtual monitors, so the tablet goes by its shape instead of its connector name.
        name = lambda l: f'tablet {self.w}x{self.h}' if l[5][0][1] == 'MetaVendor' else '+'.join(k[0] for k in l[5])
        return serial, mode, {name(l): l for l in logs}

    def save_layout(self):
        self.saver = None
        if self.arranging or self.checking or not self.node: return False
        _, _, logs = self.state()
        if f'tablet {self.w}x{self.h}' not in logs: return False
        saved = load_layouts()
        now = {n: [l[0], l[1], l[2], 0 if n.startswith('tablet') else l[3], l[4]] for n, l in logs.items()}
        if saved.get(' | '.join(sorted(now))) != now:
            saved[' | '.join(sorted(now))] = now
            try:
                with open(LAYOUTS + '.new', 'w') as f: json.dump(saved, f, indent=1)
                os.replace(LAYOUTS + '.new', LAYOUTS)
            except OSError as e: log('Could not save the monitor layout:', e)
        return False

    def arrange(self, scale, use_saved):
        """Put the tablet back where it was last time, or at least keep its scale."""
        self.arranging = None
        if not self.node: return False
        serial, mode, logs = self.state()
        saved = load_layouts().get(' | '.join(sorted(logs))) if use_saved else None
        same = {n: [l[0], l[1], scale if n.startswith('tablet') else l[2], 0 if n.startswith('tablet') else l[3], l[4]]
                for n, l in logs.items()}
        for want in filter(None, (saved, same)):
            new, differs = [], False
            for n, l in logs.items():
                x, y, sc, t, primary = want[n]
                sc = min(mode[l[5][0][0]][5], key=lambda v: abs(v - sc))
                differs |= (x, y, t, primary) != (l[0], l[1], l[3], l[4]) or abs(sc - l[2]) > .01
                new.append((x, y, sc, t, primary, [(k[0], mode[k[0]][0], {}) for k in l[5]]))
            if not differs: break
            try:
                self.call(DC, DCP, DC, 'ApplyMonitorsConfig', GLib.Variant('(uua(iiduba(ssa{sv}))a{sv})', (serial, 1, new, {})))
                break
            except GLib.Error as e: log('GNOME kept its own layout:', e.message.split(': ')[-1])
        return False

    def sample(self, sink, gen):
        smp = sink.emit('pull-sample')
        buf, c = smp.get_buffer(), smp.get_caps().get_structure(0)
        size = c.get_value('width'), c.get_value('height')
        key = not buf.has_flags(Gst.BufferFlags.DELTA_UNIT)
        GLib.idle_add(self.deliver, gen, size, key, buf.extract_dup(0, buf.get_size()), priority=GLib.PRIORITY_HIGH)
        return Gst.FlowReturn.OK

    def deliver(self, gen, size, key, data):
        if gen == self.gen and self.pipe:      # ignore leftovers from before a reopen
            self.last = time.monotonic(); self.retries = 0
            if size != (self.w, self.h):
                self.w, self.h = size
                self.on_size(*size)
            self.on_frame(key, data)
        return False

    def want_key(self):
        if self.pipe:
            st = Gst.Structure.new_from_string('GstForceKeyUnit, all-headers=(boolean)true')
            self.out.get_static_pad('sink').push_event(Gst.Event.new_custom(Gst.EventType.CUSTOM_UPSTREAM, st))

    def notify(self, method, sig, *args):
        def done(bus, res):
            try: bus.call_finish(res)
            except GLib.Error as e: log('Input error:', method, e.message)
        self.bus.call(RD, self.rd, RD + '.Session', method, GLib.Variant(sig, args), None, 0, 1000, None, done)

    def first_touch(self):
        # Apps only learn there is a touch screen from the first tap and miss it, so spend one on the screen edge.
        if self.node and not self.down:
            self.input(dict(t='d', i=0, x=self.w - 1, y=self.h // 2)); self.input(dict(t='u', i=0, x=0, y=0))
        return False

    def input(self, e):
        if not self.rd: return
        x, y = float(e['x']) / self.scale, float(e['y']) / self.scale     # GNOME wants scaled coordinates
        if 't' in e:
            i = int(e['i'])
            if e['t'] == 'd': self.down['t', i] = 1; self.notify('NotifyTouchDown', '(sudd)', self.stream, i, x, y)
            elif e['t'] == 'm': self.notify('NotifyTouchMotion', '(sudd)', self.stream, i, x, y)
            elif self.down.pop(('t', i), None): self.notify('NotifyTouchUp', '(u)', i)
        elif 'p' in e:
            self.notify('NotifyPointerMotionAbsolute', '(sdd)', self.stream, x, y)
            if e['p'] == 'd':
                b = 273 if e.get('b') == 273 else 272
                self.down['b', b] = 1; self.notify('NotifyPointerButton', '(ib)', b, True)
            elif e['p'] == 'u': self.release('b')

    def release(self, kind=None):
        for k, v in list(self.down):
            if kind in (None, k):
                del self.down[k, v]
                self.notify(*(('NotifyTouchUp', '(u)', v) if k == 't' else ('NotifyPointerButton', '(ib)', v, False)))

    def close(self):
        if self.rd: self.release()
        if self.sub: self.bus.signal_unsubscribe(self.sub)
        self.bus.signal_unsubscribe(self.dcsub)
        GLib.source_remove(self.dog)
        for t in (self.checking, self.arranging, self.saver):
            if t: GLib.source_remove(t)
        self.stop_pipe()
        self.node = None
        try:
            if self.rd: self.call(RD, self.rd, RD + '.Session', 'Stop')
            else: self.call(SC, self.sc, SC + '.Session', 'Stop')
        except GLib.Error: pass
        log('Virtual monitor off')


class DirectInput:
    """Pointer and touch through libei. Plasma's simpler portal calls put touches on the wrong monitor."""
    ABSOLUTE, TOUCH, BUTTON = 2, 8, 32
    SEAT_ADDED, DEVICE_REMOVED, DEVICE_PAUSED, DEVICE_RESUMED, DISCONNECT = 3, 6, 7, 8, 2

    def __init__(self, fd, on_change):
        self.on_change = on_change
        L = self.L = ctypes.CDLL('libei.so.1')
        ptr, dbl, u32 = ctypes.c_void_p, ctypes.c_double, ctypes.c_uint32
        for name, res, *args in (
                ('ei_new_sender', ptr, ptr), ('ei_configure_name', None, ptr, ctypes.c_char_p), ('ei_unref', ptr, ptr),
                ('ei_setup_backend_fd', ctypes.c_int, ptr, ctypes.c_int), ('ei_get_fd', ctypes.c_int, ptr),
                ('ei_dispatch', None, ptr), ('ei_get_event', ptr, ptr), ('ei_event_get_type', ctypes.c_int, ptr),
                ('ei_event_get_seat', ptr, ptr), ('ei_event_get_device', ptr, ptr), ('ei_event_unref', ptr, ptr),
                ('ei_device_has_capability', ctypes.c_bool, ptr, ctypes.c_int), ('ei_now', ctypes.c_uint64, ptr),
                ('ei_device_start_emulating', None, ptr, u32), ('ei_device_frame', None, ptr, ctypes.c_uint64),
                ('ei_device_pointer_motion_absolute', None, ptr, dbl, dbl),
                ('ei_device_button_button', None, ptr, u32, ctypes.c_bool), ('ei_device_touch_new', ptr, ptr),
                ('ei_touch_down', None, ptr, dbl, dbl), ('ei_touch_motion', None, ptr, dbl, dbl),
                ('ei_touch_up', None, ptr), ('ei_touch_unref', ptr, ptr)):
            f = getattr(L, name); f.restype = res; f.argtypes = args
        self.devices, self.fingers, self.count = {}, {}, 0
        self.ei = L.ei_new_sender(None)
        L.ei_configure_name(self.ei, b'Tablet Screen')
        if L.ei_setup_backend_fd(self.ei, fd): raise OSError('Plasma refused the input connection')
        self.watch = GLib.io_add_watch(L.ei_get_fd(self.ei), GLib.PRIORITY_HIGH, GLib.IOCondition.IN | GLib.IOCondition.HUP, self.read)
        self.read()

    def read(self, *_):
        L = self.L
        L.ei_dispatch(self.ei)
        while e := L.ei_get_event(self.ei):
            kind, dev = L.ei_event_get_type(e), None
            if kind == self.SEAT_ADDED:
                caps = [ctypes.c_int(c) for c in (self.ABSOLUTE, self.TOUCH, self.BUTTON)]
                L.ei_seat_bind_capabilities(ctypes.c_void_p(L.ei_event_get_seat(e)), *caps, ctypes.c_void_p(None))
            elif kind in (self.DEVICE_RESUMED, self.DEVICE_PAUSED, self.DEVICE_REMOVED):
                dev = L.ei_event_get_device(e)
                self.devices = {c: d for c, d in self.devices.items() if d != dev}
                if kind == self.DEVICE_RESUMED:
                    self.count += 1
                    L.ei_device_start_emulating(dev, self.count)
                    self.devices.update({c: dev for c in (self.ABSOLUTE, self.TOUCH) if L.ei_device_has_capability(dev, c)})
                else: self.fingers = {i: (t, d) for i, (t, d) in self.fingers.items() if d != dev}
                self.on_change()               # the monitors may have moved
            elif kind == self.DISCONNECT: self.devices, self.fingers = {}, {}
            L.ei_event_unref(e)
            if kind == self.DISCONNECT: self.watch = None; return False
        return True

    def frame(self, dev): self.L.ei_device_frame(dev, self.L.ei_now(self.ei))

    def move(self, x, y):
        if d := self.devices.get(self.ABSOLUTE): self.L.ei_device_pointer_motion_absolute(d, x, y); self.frame(d)

    def button(self, b, down):
        if d := self.devices.get(self.ABSOLUTE): self.L.ei_device_button_button(d, b, down); self.frame(d)

    def touch(self, i, x, y, down):
        L = self.L
        if down and i not in self.fingers and (d := self.devices.get(self.TOUCH)):
            t = L.ei_device_touch_new(d); self.fingers[i] = t, d
            L.ei_touch_down(t, x, y); self.frame(d)
        elif not down and i in self.fingers:
            t, d = self.fingers[i]; L.ei_touch_motion(t, x, y); self.frame(d)

    def lift(self, i):
        if i in self.fingers:
            t, d = self.fingers.pop(i); self.L.ei_touch_up(t); self.frame(d); self.L.ei_touch_unref(t)

    def close(self):
        if self.watch: GLib.source_remove(self.watch); self.watch = None
        self.L.ei_unref(self.ei)


TOKENS = os.path.join(GLib.get_user_config_dir(), 'tabscreen-plasma.json')     # lets Plasma skip its sharing box


class PlasmaScreen(Screen):
    """The same for KDE Plasma: sharing portal for the monitor and input, kscreen-doctor for its mode.

    Plasma itself remembers scale, position and rotation, and streams rotated monitors correctly.
    """
    PORTAL, OBJ = 'org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop'
    CAST, REMOTE = 'org.freedesktop.portal.ScreenCast', 'org.freedesktop.portal.RemoteDesktop'
    TILED = '{' + ','.join(f'{f}:0x010000000000000{m}' for m in (2, 1) for f in ('AR24', 'XR24')) + '}'
    registered = False

    def __init__(self, size, on_frame, on_size, on_fail):
        self.w, self.h = size
        self.on_frame, self.on_size, self.on_fail = on_frame, on_size, on_fail
        self.node = self.pipe = self.rd = self.session = self.out_name = self.poll = None
        self.gen = self.retries = 0
        self.scale, self.down, self.gpu, self.closed = 1.0, {}, True, False
        self.pos = self.hands = None
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        if not PlasmaScreen.registered:        # ties the permission to this app, however it was started
            PlasmaScreen.registered = True
            try: self.call(self.PORTAL, self.OBJ, 'org.freedesktop.host.portal.Registry', 'Register',
                           GLib.Variant('(sa{sv})', ('tabscreen', {})))
            except GLib.Error as e: log('Plasma did not register the app name:', e.message.split(': ')[-1])
        self.dog = GLib.timeout_add(250, self.watchdog)
        self.kind = 'touch' if A.touch else 'view'
        try:
            with open(TOKENS) as f: self.tokens = json.load(f)
        except (OSError, ValueError): self.tokens = {}
        keep = {'persist_mode': GLib.Variant('u', 2)}
        if self.tokens.get(self.kind): keep['restore_token'] = GLib.Variant('s', self.tokens[self.kind])
        source = {'types': GLib.Variant('u', 4), 'cursor_mode': GLib.Variant('u', 2)}
        first = self.REMOTE if A.touch else self.CAST

        def created(res):
            self.session = res['session_handle']
            if A.touch:
                self.ask(self.REMOTE, 'SelectDevices', {'types': GLib.Variant('u', 2 | 4), **keep},
                         lambda _: self.ask(self.CAST, 'SelectSources', source, start))
            else: self.ask(self.CAST, 'SelectSources', {**source, **keep}, start)

        def start(_):
            if 'restore_token' not in keep:
                log('Plasma is asking for permission: choose "Share virtual screen", tick the box to remember it, and approve')
            self.before = {o['name']: o.get('priority', 0) for o in self.outputs() if o['enabled']}
            self.ask(first, 'Start', {}, self.started)
        self.ask(first, 'CreateSession', {'session_handle_token': GLib.Variant('s', 's' + secrets.token_hex(6))}, created)

    def ask(self, iface, method, opts, then):
        """One portal request; its answer arrives as a signal."""
        tok = 't' + secrets.token_hex(6)
        path = f"{self.OBJ}/request/{self.bus.get_unique_name()[1:].replace('.', '_')}/{tok}"

        def answer(*a):
            self.bus.signal_unsubscribe(sub)
            code, res = a[5].unpack()
            if self.closed: return
            if code: self.on_fail('Plasma was not allowed to share a virtual screen' if method == 'Start'
                                  else f'Plasma refused {method}', True)
            else: then(res)
        sub = self.bus.signal_subscribe(self.PORTAL, 'org.freedesktop.portal.Request', 'Response', path, None, 0, answer)
        opts = {'handle_token': GLib.Variant('s', tok), **opts}
        args = {'CreateSession': ('(a{sv})', (opts,)), 'Start': ('(osa{sv})', (self.session, '', opts))}
        self.call(self.PORTAL, self.OBJ, iface, method, GLib.Variant(*args.get(method, ('(oa{sv})', (self.session, opts)))))

    def started(self, res):
        if res.get('restore_token'):
            self.tokens[self.kind] = res['restore_token']
            try:
                with open(os.open(TOKENS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f: json.dump(self.tokens, f)
            except OSError as e: log('Could not remember the permission:', e)
        if not res.get('streams'): return self.on_fail('Plasma shared no screen', True)
        node, info = res['streams'][0]
        if info.get('source_type', 4) != 4:
            return self.on_fail('That shares an existing screen. Start again and choose "Share virtual screen"', True)
        self.out_name = info.get('mapping_id')
        self.rd = self.session if A.touch else None
        self.set_mode()
        self.keep_panel()
        # Capturing while Plasma is still setting the screen up gets stuck near 20 fps.
        GLib.timeout_add(1500, self.go, node)

    def go(self, node):
        if not self.closed:
            self.play(node)
            if self.rd:
                r, fds = self.bus.call_with_unix_fd_list_sync(self.PORTAL, self.OBJ, self.REMOTE, 'ConnectToEIS',
                                                              GLib.Variant('(oa{sv})', (self.session, {})), None, 0, 5000, None, None)
                self.hands = DirectInput(fds.get(r.unpack()[0]), self.poll_scale)
                self.poll = GLib.timeout_add_seconds(4, self.poll_scale)
        return False

    def kscreen(self, *cmds):
        return subprocess.run(['kscreen-doctor', *(f'output.{self.out_name}.{c}' for c in cmds)], capture_output=True, text=True, timeout=10)

    def outputs(self, text=None):
        if text is None: text = subprocess.run(['kscreen-doctor', '-j'], capture_output=True, text=True, timeout=10).stdout
        try: return json.loads(text)['outputs']
        except (ValueError, KeyError): return []

    def info(self, text=None): return next((o for o in self.outputs(text) if o['name'] == self.out_name), None)

    def keep_panel(self):
        """Turn the laptop's own screen back on if adding the tablet switched it off.

        Plasma can miss the lid opening while the laptop wakes up. It then picks its "lid closed" layout here.
        """
        off = [o['name'] for o in self.outputs() if not o['enabled'] and o['name'] in self.before
               and o['name'].startswith(('eDP', 'LVDS', 'DSI'))]
        if not off or self.lid_closed(): return
        order = sorted(self.before, key=self.before.get) + [self.out_name]
        subprocess.run(['kscreen-doctor', *(f'output.{n}.enable' for n in off),
                        *(f'output.{n}.priority.{i}' for i, n in enumerate(order, 1))], capture_output=True, timeout=10)
        log('Plasma switched the laptop screen off; turned it back on')

    def lid_closed(self):
        try: return Gio.bus_get_sync(Gio.BusType.SYSTEM).call_sync(
            'org.freedesktop.login1', '/org/freedesktop/login1', 'org.freedesktop.DBus.Properties', 'Get',
            GLib.Variant('(ss)', ('org.freedesktop.login1.Manager', 'LidClosed')), None, 0, 2000, None).unpack()[0]
        except GLib.Error: return False

    def set_mode(self):
        """Plasma starts virtual screens at 1920x1080@60. Add the mode we need, a hair above the target rate."""
        big, small = max(W, H), min(W, H)

        def good(o): return [m['id'] for m in o['modes'] if (m['size']['width'], m['size']['height']) == (big, small)
                             and A.fps <= m['refreshRate'] < A.fps + 1]
        o = self.info()
        if not o: return log('Plasma does not list the new screen; using its default size')
        if not good(o):
            # Plasma saves custom modes but shaves a little off the rate each time, so replace stale ones.
            base = [m['id'] for m in o['modes'] if m['name'] == '1920x1080@60']
            if base and len(o['modes']) > 1:
                self.kscreen(f'mode.{base[0]}')
                for _ in o['modes'][1:]: self.kscreen('removeCustomMode.0')
            self.kscreen(f'addCustomMode.{big}.{small}.{A.fps * 1000 + 300}.full')
            o = self.info() or o
        cmds = []
        if good(o) and o.get('currentModeId') not in good(o): cmds.append(f'mode.{good(o)[0]}')
        if (o['rotation'] in (2, 8)) != (self.h > self.w): cmds.append('rotation.right' if self.h > self.w else 'rotation.none')
        if A.scale: cmds.append(f'scale.{A.scale}')
        if cmds: self.kscreen(*cmds)
        self.scale = A.scale or o['scale']

    def source(self, node):
        r, fds = self.bus.call_with_unix_fd_list_sync(self.PORTAL, self.OBJ, self.CAST, 'OpenPipeWireRemote',
                                                      GLib.Variant('(oa{sv})', (self.session, {})), None, 0, 5000, None, None)
        # max-framerate=0/1 turns off KWin's own limiter, which otherwise drops about 5% of the frames.
        # Only plain tiled buffers: GStreamer cannot import the compressed ones KWin prefers.
        head = f'pipewiresrc fd={fds.get(r.unpack()[0])} path={node} keepalive-time=100 do-timestamp=true '
        if self.gpu: return head + f'! video/x-raw(memory:DMABuf),format=DMA_DRM,drm-format=(string){self.TILED},max-framerate=(fraction)0/1 '
        return head + 'always-copy=true ! video/x-raw,max-framerate=(fraction)0/1 '

    def broken(self, why):
        # Normal for a moment while Plasma rebuilds the stream, e.g. after a change in System Settings.
        self.retries += 1
        if self.retries == 5 and self.gpu:
            self.gpu = False; log('Falling back to slower capture:', why)
        if self.retries > 9: return self.on_fail(why)
        self.stop_pipe()
        GLib.timeout_add(300, self.reopen)

    def reopen(self, size=None):
        if self.closed or not self.node: return False
        if size and (size[1] > size[0]) != (self.h > self.w):
            self.kscreen('rotation.right' if size[1] > size[0] else 'rotation.none')
            self.last = time.monotonic() + 1.5       # keep the watchdog out of it
            GLib.timeout_add(1200, self.reopen)
            return False
        self.stop_pipe()
        self.on_size(self.w, self.h)
        self.play(self.node)
        return False

    def poll_scale(self):
        def done(p, res):
            o = self.info(p.communicate_utf8_finish(res)[1])
            if o: self.scale, self.pos = o['scale'], (o['pos']['x'], o['pos']['y'])
        Gio.Subprocess.new(['kscreen-doctor', '-j'], Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE
                           ).communicate_utf8_async(None, None, done)
        return True

    def notify(self, method, sig, *args):
        """Takes GNOME's calls. Positions become desktop coordinates, kept inside the tablet's monitor."""
        def place(x, y):
            return [p + min(max(v, 0), size / self.scale - 1) for p, v, size in zip(self.pos, (x, y), (self.w, self.h))]
        if not self.hands: return
        if method == 'NotifyTouchUp': self.hands.lift(*args)
        elif method == 'NotifyPointerButton': self.hands.button(*args)
        elif not self.pos: return
        elif method == 'NotifyPointerMotionAbsolute': self.hands.move(*place(*args[1:]))
        else: self.hands.touch(args[1], *place(*args[2:]), method == 'NotifyTouchDown')

    stream = None

    def close(self):
        if self.rd: self.release()
        self.closed = True
        if self.hands: self.hands.close(); self.hands = None
        for t in (self.dog, self.poll):
            if t: GLib.source_remove(t)
        self.stop_pipe()
        self.node = None
        try: self.call(self.PORTAL, self.session, 'org.freedesktop.portal.Session', 'Close') if self.session else None
        except GLib.Error: pass
        log('Virtual monitor off')


class Server:
    def __init__(self):
        self.ws = self.screen = self.off = self.portrait = self.fatal = None
        self.reset()
        self.http = Soup.Server()
        self.http.add_handler('/', self.page)
        self.http.add_websocket_handler('/ws', ORIGIN, None, self.connect)
        self.http.listen_local(A.port, Soup.ServerListenOptions.IPV4_ONLY)

    def reset(self):
        self.seq = 0; self.acked = -1; self.resync = True; self.sent = {}
        self.n = self.bytes = self.drops = 0; self.lat = []; self.t0 = time.monotonic()

    def page(self, _s, m, path, _q):
        if path != '/': return m.set_status(404, None)
        cfg = json.dumps(dict(w=W, h=H, codec=A.codec, touch=A.touch, stats=A.stats, sw=A.no_adb))
        m.get_response_headers().append('Cache-Control', 'no-store')
        m.get_response_headers().append('X-Frame-Options', 'DENY')
        m.set_status(200, None)
        m.set_response('text/html', Soup.MemoryUse.COPY, PAGE.replace('__CFG__', cfg).encode())

    def connect(self, _s, m, _p, ws):
        qs = parse_qs(m.get_uri().get_query() or '')
        t = qs.get('t', [''])[0]
        if not secrets.compare_digest(t.encode(), TOKEN.encode()):
            return ws.close(1008, 'bad token')
        old, self.ws = self.ws, ws
        if old: old.close(1000, 'replaced')
        if self.off: GLib.source_remove(self.off); self.off = None
        self.reset()
        ws.connect('message', self.message)
        ws.connect('closed', self.closed)
        log('Tablet connected')
        portrait = qs.get('p') == ['1']
        if self.screen:
            self.resized(self.screen.w, self.screen.h)
            self.turned(portrait)
            self.screen.want_key()
        else:
            self.portrait = portrait
            self.resized(*shape(portrait))
            try:
                self.screen = Desktop(shape(portrait), self.frame, self.resized, self.fail)
                log('Virtual monitor on: %dx%d@%d, %s %d Mbit/s' % (*shape(portrait), A.fps, A.codec, A.bitrate))
            except GLib.Error as e: self.fail(e.message)

    def turned(self, portrait):
        """The tablet was turned: match it. A choice made in Settings stands until the next turn."""
        if portrait == self.portrait: return
        self.portrait = portrait
        if self.screen and self.screen.node and (self.screen.w, self.screen.h) != shape(portrait):
            log('Tablet turned')
            self.screen.reopen(shape(portrait))

    def resized(self, w, h):
        # The tablet starts a new decoder, so frames still in flight will never be acknowledged.
        self.resync = True; self.acked = self.seq - 1; self.sent.clear()
        if self.ws and self.ws.get_state() == Soup.WebsocketState.OPEN: self.ws.send_text(json.dumps(dict(w=w, h=h)))

    def fail(self, why, fatal=False):
        if fatal: self.fatal = why; loop.quit()
        log('ERROR:', why)
        s, self.screen = self.screen, None
        if s: s.close()
        if self.ws: self.ws.close(1011, None)

    def closed(self, ws):
        if ws is not self.ws: return
        self.ws = None; log('Tablet disconnected')
        if self.screen: self.screen.release() if A.touch else None
        self.off = GLib.timeout_add_seconds(5, self.idle_off)

    def idle_off(self):
        self.off = None
        s, self.screen = self.screen, None
        if s: s.close()
        return False

    def frame(self, key, data):
        if not self.ws or self.ws.get_state() != Soup.WebsocketState.OPEN: return False
        behind = self.seq - 1 - self.acked
        if self.resync:
            if not key:
                if self.seq == 0 or behind <= 2: self.screen and self.screen.want_key()
                return False
            self.resync = False
        elif behind > MAX_INFLIGHT and self.acked >= 0:
            self.resync = True; self.drops += 1
            return False
        self.sent[self.seq] = time.monotonic()
        self.ws.send_message(Soup.WebsocketDataType.BINARY,
                             GLib.Bytes.new(struct.pack('<BxxxI', key, self.seq) + data))
        self.seq += 1; self.n += 1; self.bytes += len(data)
        return False

    def message(self, ws, _type, data):
        if ws is not self.ws: return
        try:
            e = json.loads(data.get_data())
            if 'a' in e:
                self.acked = max(self.acked, int(e['a']))
                t = self.sent.get(self.acked)
                if t: self.lat.append((time.monotonic() - t) * 1000)
                for k in [k for k in self.sent if k <= self.acked]: del self.sent[k]
            elif 'err' in e: log('Tablet decoder error:', str(e['err'])[:200])
            elif 'stats' in e: self.stats(e['stats'])
            elif 'portrait' in e: self.turned(bool(e['portrait']))
            elif self.screen: self.screen.input(e)
        except (ValueError, KeyError, TypeError, AttributeError): pass

    def stats(self, c):
        dt = time.monotonic() - self.t0; l = sorted(self.lat) or [0]
        log(f'sent {self.n/dt:.0f} fps {self.bytes*8/dt/1e6:.1f} Mbit/s | tablet {c} | '
            f'send->decoded median {l[len(l)//2]:.1f} ms, p95 {l[int(len(l)*.95)]:.1f} ms | resyncs {self.drops}')
        self.n = self.bytes = 0; self.lat = []; self.t0 = time.monotonic()


def adb(*a): return subprocess.run(['adb', *a], capture_output=True, text=True, timeout=20)


RATE = 'min_refresh_rate'              # Android system setting
rates = {}                             # tablet serial -> value to put back on exit


def hold_rate(serial):
    """Stop Android dropping the panel to 60 Hz while nobody touches it. Undone by restore_rates()."""
    if serial not in rates:
        old = adb('-s', serial, 'shell', 'settings', 'get', 'system', RATE).stdout.strip()
        # Our own value left behind by a run that lost the cable: treat it as unset.
        rates[serial] = None if old in ('', 'null', f'{A.fps}.0') else old
    adb('-s', serial, 'shell', 'settings', 'put', 'system', RATE, f'{A.fps}.0')


def restore_rates():
    for serial, old in rates.items():
        try:
            r = adb('-s', serial, 'shell', 'settings', *(('delete', 'system', RATE) if old is None else ('put', 'system', RATE, old)))
            if r.returncode == 0: log('Tablet refresh rate setting restored')
            else: log('Could not restore the tablet refresh rate (cable unplugged?); the next run will clean it up')
        except subprocess.TimeoutExpired: log('Tablet did not answer; its refresh rate setting was not restored')


def adb_loop():
    """Set up the USB tunnel and open Chrome whenever a tablet is plugged in."""
    seen, told = None, None
    while True:
        try:
            rows = [r.split() for r in adb('devices').stdout.splitlines()[1:] if r.strip()]
            ok = [r[0] for r in rows if r[1] == 'device']
            state = ('ready' if len(ok) == 1 else 'many' if ok else
                     'unauthorized' if any(r[1] == 'unauthorized' for r in rows) else 'none')
            if state != told:
                told = state
                if state == 'none': log('Waiting for the tablet: plug it in with USB debugging on')
                if state == 'unauthorized': log('Accept "Allow USB debugging" on the tablet')
                if state == 'many': log('More than one Android device attached; unplug the others')
            if state == 'ready' and ok[0] != seen:
                r = adb('-s', ok[0], 'reverse', f'tcp:{A.port}', f'tcp:{A.port}')
                if r.returncode: log('adb reverse failed:', r.stderr.strip())
                else:
                    seen = ok[0]
                    if A.fps > 60: hold_rate(seen)
                    log('USB tunnel ready, opening Chrome on the tablet')
                    r = adb('-s', seen, 'shell', 'am', 'start', '-a', 'android.intent.action.VIEW',
                            '-d', f"'{URL}'", '-p', 'com.android.chrome',
                            '--es', 'com.android.browser.application_id', 'tabscreen')   # reuse one tab
                    if r.returncode or 'Error' in r.stdout + r.stderr: log('Could not open Chrome:', (r.stdout + r.stderr).strip()[-300:])
            elif state != 'ready': seen = None
        except (subprocess.TimeoutExpired, IndexError): pass
        time.sleep(2)


if __name__ == '__main__':
    Gst.init(None)
    desktop = os.environ.get('XDG_CURRENT_DESKTOP', '').upper()
    Desktop = PlasmaScreen if 'KDE' in desktop else Screen
    if os.environ.get('XDG_SESSION_TYPE') == 'x11' or not ('KDE' in desktop or 'GNOME' in desktop):
        die('Tablet Screen needs GNOME or Plasma on Wayland.')
    if not A.no_adb and not shutil.which('adb'):
        die('adb is missing. Install it with: sudo apt install adb')
    try: srv = Server()
    except GLib.Error: die('Already running (or something else is using port %d).' % A.port)
    loop = GLib.MainLoop()
    signal.signal(signal.SIGINT, lambda *_: loop.quit()); signal.signal(signal.SIGTERM, lambda *_: loop.quit())
    signal.signal(signal.SIGHUP, lambda *_: loop.quit())   # terminal tab closed
    GLib.timeout_add(300, lambda: True)   # lets Python handle Ctrl+C promptly
    print('Tablet Screen is running. Keep this window open; close it or press Ctrl+C to stop.\n', flush=True)
    if A.no_adb: log('Open', URL)
    else: threading.Thread(target=adb_loop, daemon=True).start()
    loop.run()
    if srv.screen: srv.screen.close()
    restore_rates()
    if srv.fatal: die(srv.fatal)
