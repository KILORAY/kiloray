package app.kiloray.armprobe;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

public final class MainActivity extends Activity {
    private static native int compute(int challenge);

    @Override
    protected void onCreate(Bundle savedState) {
        super.onCreate(savedState);
        int challenge = getIntent().getIntExtra("challenge", -1);
        if (challenge < 0) {
            finish();
            return;
        }
        System.loadLibrary("armprobe");
        int value = compute(challenge);
        Log.i("KilorayArm64", "jni " + challenge + " " + value);
        TextView label = new TextView(this);
        label.setGravity(android.view.Gravity.CENTER);
        label.setText("KILORAY · ARM64 JNI\n" + value);
        setContentView(label);
    }
}
