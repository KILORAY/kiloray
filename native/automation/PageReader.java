package app.kiloray.automation;

import android.app.UiAutomation;
import android.graphics.Rect;
import android.os.HandlerThread;
import android.view.accessibility.AccessibilityNodeInfo;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.concurrent.TimeoutException;
import org.json.JSONArray;
import org.json.JSONObject;

// A per-job, stdin-only reader. No listener, no persistent accessibility settings.
public final class PageReader {
    private static String str(CharSequence v) {
        return v == null ? "" : v.subSequence(0, Math.min(v.length(), 256)).toString();
    }
    private static int count;
    private static void walk(AccessibilityNodeInfo n, JSONArray out, int depth) throws Exception {
        if (n == null || depth > 48 || ++count > 900) return;
        if (n.isVisibleToUser()) {
            Rect b = new Rect();
            n.getBoundsInScreen(b);
            JSONObject item = new JSONObject()
                .put("text", n.isPassword() ? "" : str(n.getText()))
                .put("content_desc", n.isPassword() ? "" : str(n.getContentDescription()))
                .put("resource_id", str(n.getViewIdResourceName()))
                .put("package", str(n.getPackageName())).put("class_name", str(n.getClassName()))
                .put("enabled", n.isEnabled()).put("clickable", n.isClickable())
                .put("bounds", new JSONArray().put(b.left).put(b.top).put(b.right).put(b.bottom));
            out.put(item);
        }
        for (int i=0; i<n.getChildCount() && count<900; i++) walk(n.getChild(i),out,depth+1);
    }
    public static void main(String[] args) throws Exception {
        android.os.Looper.prepareMainLooper();
        HandlerThread thread = new HandlerThread("KilorayPageReader");
        thread.start();
        UiAutomation ui = null;
        try {
            Class<?> conn = Class.forName("android.app.UiAutomationConnection");
            ui = UiAutomation.class.getConstructor(android.os.Looper.class,
                    Class.forName("android.app.IUiAutomationConnection"))
                .newInstance(thread.getLooper(), conn.getConstructor().newInstance());
            UiAutomation.class.getMethod("connect", int.class).invoke(ui, 1);
            android.accessibilityservice.AccessibilityServiceInfo info = ui.getServiceInfo();
            info.flags |= android.accessibilityservice.AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
            ui.setServiceInfo(info);
            BufferedReader reader = new BufferedReader(new InputStreamReader(System.in));
            while ("page".equals(reader.readLine())) {
                try { ui.waitForIdle(75, 450); } catch (TimeoutException ignored) {}
                JSONArray nodes = new JSONArray();
                count=0;
                walk(ui.getRootInActiveWindow(),nodes,0);
                System.out.println(nodes.toString());
                System.out.flush();
            }
        } finally {
            if (ui != null) try { UiAutomation.class.getMethod("disconnect").invoke(ui); } catch (Exception ignored) {}
            thread.quitSafely();
        }
    }
}
