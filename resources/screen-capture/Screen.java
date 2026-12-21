package app.kiloray.codec;

import android.graphics.PixelFormat;
import android.hardware.HardwareBuffer;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.Image;
import android.media.ImageReader;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.MessageQueue;
import android.os.MessageQueue.OnFileDescriptorEventListener;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructPollfd;
import android.view.Surface;

import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.lang.reflect.InvocationTargetException;
import java.nio.ByteBuffer;
import java.util.zip.CRC32;

/**
 * Android 16 shell display mirror. FD 2 carries diagnostics.
 * --size prints logical width, height and rotation. Otherwise pass
 * width height maxFps seconds [idleMs [session]]. Use 0 0 for original size,
 * seconds=0 until disconnect, idleMs=0 for new frames only. Keep controls on
 * display 0. Tightly packed RGBA goes to stdout unless a session is specified,
 * in which case it goes only to the host's corresponding Unix stream socket.
 */
public final class Screen implements ImageReader.OnImageAvailableListener {
    private static final PrintStream log = new PrintStream(new FileOutputStream(FileDescriptor.err), true);
    private static final long SECOND = 1000000000L;
    private Image pending;
    private Exception captureError;
    private boolean closed;
    private int received;
    private volatile long interactiveUntil;

    // Drop stale images rather than queueing full frames or blocking the compositor.
    @Override public void onImageAvailable(ImageReader reader) {
        synchronized (this) {
            if (closed || captureError != null) return;
            try {
                Image next = reader.acquireLatestImage();
                if (next == null) return;
                // When waiting for the next sample the reader already has a
                // deadline. Replacing its pending image need not wake it.
                if (pending != null) pending.close();
                else notifyAll();
                pending = next;
                received++;
            } catch (Exception e) {
                captureError = e;
                notifyAll();
            }
        }
    }

    private synchronized void close() {
        closed = true;
        if (pending != null) pending.close();
        pending = null;
    }

    private static int[] displaySize() throws Exception {
        Class<?> c = Class.forName("android.hardware.display.DisplayManagerGlobal");
        Object service = c.getMethod("getInstance").invoke(null);
        Object info = c.getMethod("getDisplayInfo", int.class).invoke(service, 0);
        if (info == null) throw new IOException("No primary display");
        return new int[] { info.getClass().getField("logicalWidth").getInt(info),
                           info.getClass().getField("logicalHeight").getInt(info),
                           info.getClass().getField("rotation").getInt(info) };
    }

    private static VirtualDisplay mirror(int w, int h, Surface surface) throws Exception {
        // Android 16 DisplayManager's static mirroring API. No secure-capture flag.
        VirtualDisplay display = (VirtualDisplay) DisplayManager.class.getMethod("createVirtualDisplay",
                String.class, int.class, int.class, int.class, Surface.class)
                .invoke(null, "Kiloray output", w, h, 0, surface);
        if (display == null) throw new IOException("Display mirror unavailable");
        return display;
    }

    private static void nonBlocking(FileDescriptor fd) throws ErrnoException {
        int flags = Os.fcntlInt(fd, OsConstants.F_GETFL, 0);
        Os.fcntlInt(fd, OsConstants.F_SETFL, flags | OsConstants.O_NONBLOCK);
    }

    // In direct mode ADB stdin is an optional wake hint, never a control
    // protocol. Share the image callback looper so no reader thread can
    // outlive a session. A closed or unavailable stdin disables only hints.
    private MessageQueue listenForInput(Looper looper) {
        final MessageQueue queue = looper.getQueue();
        final byte[] hints = new byte[256];
        final int input = OnFileDescriptorEventListener.EVENT_INPUT;
        try {
            nonBlocking(FileDescriptor.in);
            queue.addOnFileDescriptorEventListener(FileDescriptor.in, input, (fd, events) -> {
                if ((events & input) == 0) return 0;
                try {
                    if (Os.read(fd, hints, 0, hints.length) <= 0) return 0;
                } catch (ErrnoException e) {
                    return e.errno == OsConstants.EAGAIN ? input : 0;
                } catch (IOException | RuntimeException e) {
                    return 0;
                }
                synchronized (Screen.this) {
                    if (closed) return 0;
                    long now = System.nanoTime();
                    if (now >= interactiveUntil) Screen.this.notifyAll();
                    interactiveUntil = now + 300_000_000L;
                }
                return input;
            });
            return queue;
        } catch (ErrnoException | RuntimeException unavailable) {
            return null;
        }
    }

    private static LocalSocket connect(String session) throws Exception {
        if (session == null) return null;
        if (!session.matches("[0-9a-f]{32}")) throw new IllegalArgumentException("Invalid capture session");
        LocalSocketAddress endpoint = new LocalSocketAddress("/dev/kiloray-stream/" + session + ".sock",
                LocalSocketAddress.Namespace.FILESYSTEM);
        // LocalSocket.connect(address, timeout) is unsupported. Create its FD
        // before connect and use nonblocking mode even for a full accept queue.
        for (int attempt = 0; attempt < 20; attempt++) {
            if (attempt != 0) Thread.sleep(50);
            LocalSocket socket = new LocalSocket(LocalSocket.SOCKET_STREAM);
            boolean connected = false;
            try {
                socket.getOutputStream();
                nonBlocking(socket.getFileDescriptor());
                socket.connect(endpoint);
                connected = true;
                return socket;
            } catch (IOException unavailable) {
                // A just-created listener may not yet be visible in the mount.
            } finally {
                if (!connected) socket.close();
            }
        }
        throw new IOException("Local display stream unavailable");
    }

    /** One frame in flight, with a bounded wait for a stalled consumer. */
    private static final class Output {
        final StructPollfd[] fds = {new StructPollfd()};

        Output(LocalSocket socket) throws ErrnoException {
            fds[0].fd = socket == null ? FileDescriptor.out : socket.getFileDescriptor();
            if (socket == null) nonBlocking(fds[0].fd);
        }

        void check(int timeoutMs) throws Exception {
            // ERR and HUP are reported even when events=0 during idle periods.
            fds[0].events = (short)(timeoutMs > 0 ? OsConstants.POLLOUT : 0);
            fds[0].revents = 0;
            int count = Os.poll(fds, timeoutMs);
            if ((fds[0].revents & (OsConstants.POLLERR | OsConstants.POLLHUP | OsConstants.POLLNVAL)) != 0)
                throw new IOException("Output closed");
            if (timeoutMs > 0 && count == 0) throw new IOException("Output stalled");
        }

        void write(ByteBuffer bytes) throws Exception {
            bytes.position(0);
            long deadline = System.nanoTime() + 5L * SECOND;
            while (bytes.hasRemaining()) {
                try {
                    if (Os.write(fds[0].fd, bytes) <= 0) throw new IOException("Output closed");
                } catch (ErrnoException e) {
                    if (e.errno != OsConstants.EAGAIN) throw e;
                    long remaining = deadline - System.nanoTime();
                    if (remaining <= 0) throw new IOException("Output stalled");
                    check((int)Math.max(1L, remaining / 1000000L));
                }
            }
        }
    }

    private void stream(int w, int h, int fps, int seconds, int idleMs, int[] original, Output output)
            throws Exception {
        final long period = SECOND / fps;
        final long idle = idleMs == 0 ? Long.MAX_VALUE : Math.max(period, Math.min(500, idleMs) * 1000000L);
        // Only suppress repeats for adaptive output. Periodic refresh always
        // sends the latest pixels, even on a checksum collision.
        final CRC32 crc = idleMs > 0 && idle > 2 * period ? new CRC32() : null;
        long signature = -1, lastChange = 0;
        long firstDeadline = System.nanoTime() + 10L * SECOND;
        long start = 0, until = Long.MAX_VALUE, last = 0, next = 0, checkAt = 0;
        int written = 0, changed = 0, skipped = 0;
        boolean backedOff = false;
        Image current = null;
        ByteBuffer cached = null, scratch = null;
        try {
            for (;;) {
                long tick = System.nanoTime();
                if (tick >= checkAt) {
                    output.check(0);
                    int[] dims = displaySize();
                    if (dims[0] != original[0] || dims[1] != original[1])
                        throw new IOException("Screen size changed, re-query display size");
                    checkAt = tick + SECOND;
                }
                Image fresh;
                synchronized (this) {
                    for (;;) {
                        if (captureError != null) throw captureError;
                        long now = System.nanoTime();
                        if (now >= until) return;
                        if (written == 0 && now >= firstDeadline) throw new IOException("No mirror frame within 10 seconds");
                        if (now < interactiveUntil && written > 0) {
                            // Cancel the idle delay once. More hints extend
                            // the window without bypassing the frame budget.
                            next = backedOff ? last + period : Math.max(next, last + period);
                            backedOff = false;
                        }
                        if (now >= checkAt || (pending != null && now >= next)
                                || (written > 0 && now - last >= idle)) break;
                        long wake = Math.min(checkAt, written == 0 ? firstDeadline : until);
                        if (pending != null) wake = Math.min(wake, next);
                        if (written > 0 && idleMs > 0) wake = Math.min(wake, last + idle);
                        long delay = Math.max(1L, wake - now);
                        wait(delay / 1000000L, (int)(delay % 1000000L));
                    }
                    if (System.nanoTime() >= checkAt) continue;
                    fresh = pending;
                    pending = null;
                }
                if (fresh != null) {
                    if (current != null) current.close();
                    current = fresh;
                    Image.Plane[] planes = fresh.getPlanes();
                    if (fresh.getWidth() != w || fresh.getHeight() != h || planes.length != 1
                            || planes[0].getPixelStride() != 4 || planes[0].getRowStride() < w * 4)
                        throw new IOException("Unexpected mirror image geometry or format");
                    int stride = planes[0].getRowStride();
                    ByteBuffer src = planes[0].getBuffer();
                    if (stride == w * 4) {
                        src.limit(w * h * 4);
                        cached = src;
                    } else {
                        if (scratch == null) scratch = ByteBuffer.allocateDirect(w * h * 4);
                        scratch.clear();
                        for (int y=0; y<h; y++) {
                            src.limit(y * stride + w * 4);
                            src.position(y * stride);
                            scratch.put(src);
                        }
                        scratch.flip();
                        cached = scratch;
                    }
                    if (changed == 0) log.println("ready rgba " + w + "x" + h + " row_stride=" + stride);
                }
                long now = System.nanoTime();
                if (written == 0) {
                    start = now;
                    if (seconds > 0) until = start + seconds * SECOND;
                    next = now;
                }
                boolean repeated = false;
                if (fresh != null && crc != null) {
                    crc.reset();
                    crc.update(cached);
                    repeated = crc.getValue() == signature;
                    if (!repeated) lastChange = now;
                    signature = crc.getValue();
                }
                if (fresh != null) {
                    // Some compositors continue posting identical buffers at
                    // display refresh rate. Drain them, but map pixels and run
                    // CRC at most every 100 ms once idle. A changed sample
                    // immediately resumes the requested rate. Cached keepalives
                    // do not postpone the first callback after a quiet screen.
                    boolean interactive = now < interactiveUntil;
                    backedOff = !interactive && repeated && now - lastChange >= SECOND && period < SECOND / 10;
                    if (backedOff) next = now + SECOND / 10;
                    else if (interactive) next = now + period;
                    else next = Math.min(now + period, Math.max(next + period, now + period / 2));
                    if (repeated && now - last < idle) {
                        skipped++;
                        continue;
                    }
                }
                if (fresh != null) changed++;
                last = now;
                output.write(cached);
                written++;
            }
        } finally {
            if (current != null) current.close();
            long ms = start == 0 ? 0 : (System.nanoTime() - start) / 1000000;
            log.println("stats frames=" + written + " fresh=" + changed + " acquired=" + received
                    + " elapsed_ms=" + ms + " skipped=" + skipped);
        }
    }

    private void run(String[] args) throws Exception {
        Looper.prepareMainLooper();
        int[] original = displaySize();
        if (args.length == 1 && args[0].equals("--size")) {
            new PrintStream(new FileOutputStream(FileDescriptor.out), true).println(
                    original[0] + " " + original[1] + " " + original[2]);
            return;
        }
        if (args.length < 4 || args.length > 6)
            throw new IllegalArgumentException("width height fps seconds [idleMs [session]]");
        int w = Integer.parseInt(args[0]), h = Integer.parseInt(args[1]);
        int fps = Integer.parseInt(args[2]), seconds = Integer.parseInt(args[3]);
        int idleMs = args.length >= 5 ? Integer.parseInt(args[4]) : 500;
        String session = args.length == 6 ? args[5] : null;
        if (w == 0 && h == 0) { w = original[0]; h = original[1]; }
        if (w < 2 || h < 2 || w > 4096 || h > 4096 || w * h > 4096 * 2160
                || (w | h) % 2 != 0 || fps < 1 || fps > 120 || seconds < 0 || seconds > 86400
                || idleMs < 0 || idleMs > 60000) throw new IllegalArgumentException("Invalid geometry or timing");
        if (Math.abs((long) w * original[1] - (long) h * original[0]) > 2L * Math.max(original[0], original[1]))
            throw new IllegalArgumentException("Use the primary display aspect ratio for touch alignment");
        log.println("input display=0 size=" + original[0] + "x" + original[1] + " rotation=" + original[2]
                + " pid=" + android.os.Process.myPid() + " transport=" + (session == null ? "adb" : "socket"));
        HandlerThread callback = new HandlerThread("KiloMirror");
        callback.start();
        MessageQueue hints = null;
        try (LocalSocket socket = connect(session);
             ImageReader reader = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888,
                4, HardwareBuffer.USAGE_CPU_READ_OFTEN)) {
            if (socket != null) hints = listenForInput(callback.getLooper());
            reader.setOnImageAvailableListener(this, new Handler(callback.getLooper()));
            VirtualDisplay display = mirror(w, h, reader.getSurface());
            try {
                stream(w, h, fps, seconds, idleMs, original, new Output(socket));
            } finally {
                close();
                display.release();
            }
        } finally {
            close();
            if (hints != null) hints.removeOnFileDescriptorEventListener(FileDescriptor.in);
            callback.quitSafely();
            callback.join(500L);
        }
    }

    public static void main(String[] args) {
        try {
            new Screen().run(args);
        } catch (Throwable error) {
            if (error instanceof InvocationTargetException && error.getCause() != null) error = error.getCause();
            error.printStackTrace(log);
            System.exit(1);
        }
        System.exit(0);
    }
}
