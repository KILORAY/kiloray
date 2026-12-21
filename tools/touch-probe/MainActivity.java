package dev.kiloray.touchprobe;
import android.app.Activity;
import android.os.Bundle;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.view.Choreographer;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;

public final class MainActivity extends Activity {
    private Probe probe;
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().setDecorFitsSystemWindows(false);
        probe = new Probe();
        setContentView(probe);
    }
    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused) {
            WindowInsetsController controller = getWindow().getInsetsController();
            controller.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            controller.hide(WindowInsets.Type.systemBars());
        }
    }
    @Override protected void onResume() {
        super.onResume();
        // A static test still invalidates on every touch and draws the same counter.
        if (!getIntent().getBooleanExtra("static", false))
            Choreographer.getInstance().postFrameCallback(probe);
    }
    @Override protected void onPause() {
        Choreographer.getInstance().removeFrameCallback(probe);
        super.onPause();
    }

    private final class Probe extends View implements Choreographer.FrameCallback {
        private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Paint stripe = new Paint();
        private final int[] chips = {0xff89c5e8,0xffffc77f,0xffbbb0e8,0xff86c5af,0xffdb9088};
        private int count;
        private long start, tick = -1;
        private String label = "Touch  0";
        Probe() { super(MainActivity.this); }
        @Override public void doFrame(long nanos) {
            if (start == 0) start = nanos;
            long next = ((nanos - start + 2000000L) * 30L) / 1000000000L;
            if (next != tick) { tick = next; invalidate(); }
            Choreographer.getInstance().postFrameCallback(this);
        }
        @Override public boolean onTouchEvent(MotionEvent e) {
            if (e.getActionMasked() == MotionEvent.ACTION_DOWN) {
                count = e.getY() < getHeight() * .13f && e.getX() > getWidth() * .66f ? 0 : ((count + 1) & 63);
                label = "Touch  " + count;
                invalidate();
            }
            return true;
        }
        @Override protected void onDraw(Canvas c) {
            int width = getWidth(), height = getHeight();
            float w = width, h = height;
            c.drawColor(0xff15171b);
            float unit = h * .105f;
            int base = (int)(Math.max(0L, tick) % 1440L);
            for (int i = 0; i < 12; i++) {
                int row = base / 12 + i;
                float y = (i - (base % 12) / 12f) * unit;
                p.setColor(0xff272a30);
                c.drawRoundRect(.04f*w, y, .96f*w, y + unit*.88f, w*.03f, w*.03f, p);
                p.setColor(chips[row % 5]);
                c.drawCircle(w*.13f, y + unit*.44f, Math.min(w*.048f, unit*.27f), p);
                p.setColor(0xffd2d3d5);
                c.drawRoundRect(.23f*w, y+unit*.25f, (.55f + (row%6)*.05f)*w, y+unit*.36f, 4, 4, p);
                p.setColor(0xff898d91);
                c.drawRoundRect(.23f*w, y+unit*.52f, (.44f + (row%8)*.04f)*w, y+unit*.61f, 4, 4, p);
            }
            p.setColor(0xff15171b);
            c.drawRect(0,0,w,h*.12f,p);
            p.setTextSize(w*.052f);
            p.setColor(0xfff3f1eb);
            c.drawText(label,.06f*w,h*.075f,p);
            p.setColor(0xfff0c88a);
            c.drawText("Reset",.76f*w,h*.075f,p);
            int bits = 0xD2D0002D | (count << 14) | ((count ^ 63) << 8);
            for (int col=0;col<32;col++) {
                stripe.setColor(((bits >>> (31-col)) & 1) != 0 ? 0xfffafafa : 0xff080808);
                c.drawRect(col*width/32, height*39/100, (col+1)*width/32, height*61/100, stripe);
            }
        }
    }
}
