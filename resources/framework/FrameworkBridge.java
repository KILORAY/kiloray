package app.kiloray.framework;

import android.accounts.Account;
import android.accounts.AccountManager;
import android.accounts.AuthenticatorDescription;
import android.app.ActivityManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.drawable.BitmapDrawable;
import android.graphics.drawable.Drawable;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.location.Location;
import android.location.LocationManager;
import android.location.provider.ProviderProperties;
import android.media.AudioManager;
import android.media.MediaScannerConnection;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.LocaleList;
import android.os.Looper;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.telephony.SubscriptionManager;
import android.telephony.TelephonyManager;
import android.app.WallpaperManager;
import android.widget.Toast;
import java.lang.reflect.Method;
import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONObject;

/** Fixed operations against the actual Android framework, run as system UID. */
public final class FrameworkBridge {
  private static Context context;

  private static Object activityManager() throws Exception {
    return Class.forName("android.app.ActivityManager").getMethod("getService").invoke(null);
  }

  private static Configuration configuration() throws Exception {
    Object service = activityManager();
    return (Configuration) Class.forName("android.app.IActivityManager").getMethod("getConfiguration").invoke(service);
  }

  private static JSONObject localeGet() throws Exception {
    Configuration config = configuration();
    LocaleList locales = config.getLocales();
    Locale primary = locales.isEmpty() ? Locale.ROOT : locales.get(0);
    return new JSONObject().put("locale", primary.toLanguageTag()).put("locales", locales.toLanguageTags())
        .put("country", primary.getCountry()).put("language", primary.getLanguage());
  }

  private static JSONObject localeSet(JSONObject payload) throws Exception {
    JSONObject previous = localeGet();
    String tags = payload.optString("locales", "");
    if (tags.isEmpty()) {
      String language = payload.optString("language", previous.getString("language"));
      String country = payload.optString("country", previous.getString("country")).toUpperCase(Locale.ROOT);
      if (!language.matches("[a-zA-Z]{2,3}") ||
          (!country.isEmpty() && !Arrays.asList(Locale.getISOCountries()).contains(country))) {
        throw new IllegalArgumentException("Invalid locale");
      }
      tags = new Locale.Builder().setLanguage(language.toLowerCase(Locale.ROOT)).setRegion(country).build().toLanguageTag();
    }
    if (tags.length() > 512 || !tags.matches("[a-zA-Z0-9,-]+")) throw new IllegalArgumentException("Invalid locale list");
    LocaleList locales = LocaleList.forLanguageTags(tags);
    if (locales.isEmpty() || locales.size() > 8) throw new IllegalArgumentException("Empty locale list");
    for (int i = 0; i < locales.size(); i++) {
      if (locales.get(i).getLanguage().isEmpty() || "und".equals(locales.get(i).toLanguageTag())) {
        throw new IllegalArgumentException("Invalid locale tag");
      }
    }
    Configuration next = new Configuration(configuration());
    next.setLocales(locales);
    try { Configuration.class.getField("userSetLocale").setBoolean(next, true); }
    catch (NoSuchFieldException ignored) { }
    Object service = activityManager();
    boolean applied = false;
    for (Method method : Class.forName("android.app.IActivityManager").getMethods()) {
      if ("updatePersistentConfigurationWithAttribution".equals(method.getName()) && method.getParameterTypes().length == 3) {
        method.invoke(service, next, "android", null); applied = true; break;
      }
    }
    if (!applied) {
      Class.forName("android.app.IActivityManager").getMethod("updatePersistentConfiguration", Configuration.class).invoke(service, next);
    }
    JSONObject actual = localeGet();
    if (!locales.toLanguageTags().equals(actual.getString("locales"))) throw new IllegalStateException("Locale readback mismatch");
    return actual;
  }

  private static JSONObject sensorInfo(Sensor sensor) throws Exception {
    boolean injectable = false;
    try { injectable = (Boolean) Sensor.class.getMethod("isDataInjectionSupported").invoke(sensor); }
    catch (ReflectiveOperationException ignored) { }
    return new JSONObject().put("type", sensor.getType()).put("name", sensor.getName())
        .put("vendor", sensor.getVendor()).put("version", sensor.getVersion())
        .put("maximum_range", sensor.getMaximumRange()).put("resolution", sensor.getResolution())
        .put("power", sensor.getPower()).put("min_delay", sensor.getMinDelay())
        .put("injection_supported", injectable);
  }

  private static JSONArray sensorList() throws Exception {
    SensorManager manager = (SensorManager) context.getSystemService(Context.SENSOR_SERVICE);
    JSONArray values = new JSONArray();
    for (Sensor sensor : manager.getSensorList(Sensor.TYPE_ALL)) values.put(sensorInfo(sensor));
    return values;
  }

  private static Sensor findSensor(SensorManager manager, int type) {
    Sensor sensor = manager.getDefaultSensor(type);
    // The virtual proximity device doesn't wake the host from suspend.
    return sensor == null ? manager.getDefaultSensor(type, false) : sensor;
  }

  private static JSONObject sensorRead(JSONObject payload) throws Exception {
    SensorManager manager = (SensorManager) context.getSystemService(Context.SENSOR_SERVICE);
    final int type = payload.getInt("type");
    Sensor sensor = findSensor(manager, type);
    if (sensor == null) return new JSONObject().put("type", type).put("values", new JSONArray()).put("available", false);
    final JSONObject result = new JSONObject().put("type", type).put("values", new JSONArray()).put("available", false);
    final CountDownLatch ready = new CountDownLatch(1);
    HandlerThread thread = new HandlerThread("kiloray-sensor-read"); thread.start();
    SensorEventListener listener = new SensorEventListener() {
      public void onAccuracyChanged(Sensor ignored, int accuracy) { }
      public void onSensorChanged(SensorEvent event) {
        if (ready.getCount() == 0) return;
        try {
          JSONArray values = new JSONArray();
          for (float value : event.values) values.put((double) value);
          result.put("values", values).put("available", true).put("timestamp", event.timestamp);
        } catch (Exception ignored) { }
        ready.countDown();
      }
    };
    try {
      if (!manager.registerListener(listener, sensor, SensorManager.SENSOR_DELAY_NORMAL, new Handler(thread.getLooper()))) {
        return result;
      }
      ready.await(Math.max(1, Math.min(payload.optInt("timeout", 1500), 5000)), TimeUnit.MILLISECONDS);
      return result;
    } finally { manager.unregisterListener(listener); thread.quitSafely(); }
  }

  private static String sensorControl(String request) throws Exception {
    LocalSocket socket = new LocalSocket();
    try {
      socket.connect(new LocalSocketAddress("kiloray_sensors", LocalSocketAddress.Namespace.RESERVED));
      socket.setSoTimeout(3000);
      socket.getOutputStream().write((request+"\n").getBytes(StandardCharsets.UTF_8));
      socket.getOutputStream().flush();
      return new BufferedReader(new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8)).readLine();
    } finally { socket.close(); }
  }

  private static boolean sensorSet(JSONObject payload) throws Exception {
    JSONArray sensors = payload.getJSONArray("sensors");
    if (sensors.length()<1 || sensors.length()>64) throw new IllegalArgumentException("Invalid sensor batch");
    SensorManager manager = (SensorManager) context.getSystemService(Context.SENSOR_SERVICE);
    java.util.HashSet<Integer> seen = new java.util.HashSet<>();
    StringBuilder request = new StringBuilder("SET ").append(sensors.length());
    for (int i=0;i<sensors.length();i++) {
      JSONObject item=sensors.getJSONObject(i);int type=item.getInt("type");
      Sensor sensor=findSensor(manager, type);
      if (sensor==null || !seen.add(type)) throw new IllegalArgumentException("Unknown or duplicate sensor");
      JSONArray values=item.optJSONArray("values");
      if(values==null) {
        values=new JSONArray();
        if(item.has("value")) values.put(item.getDouble("value"));
        else values.put(item.getDouble("x")).put(item.getDouble("y")).put(item.getDouble("z"));
      }
      if((type==14||type==16)&&values.length()==3) values.put(0).put(0).put(0);
      if(values.length()<1||values.length()>6)throw new IllegalArgumentException("Invalid dimensions");
      request.append(' ').append(type).append(' ').append(values.length());
      for(int j=0;j<values.length();j++) {
        double value=values.getDouble(j);
        if(!Double.isFinite(value))throw new IllegalArgumentException("Invalid sensor value");
        request.append(' ').append(value);
      }
    }
    String response=sensorControl(request.toString());
    if(!("OK "+sensors.length()).equals(response))throw new IllegalArgumentException("HAL rejected sensor values");
    return true;
  }

  private static JSONObject locationGet() throws Exception {
    LocationManager manager = (LocationManager) context.getSystemService(Context.LOCATION_SERVICE);
    Location newest = null;
    for (String provider : manager.getAllProviders()) {
      Location candidate = manager.getLastKnownLocation(provider);
      if (candidate != null && (newest == null || candidate.getElapsedRealtimeNanos() > newest.getElapsedRealtimeNanos())) newest = candidate;
    }
    if (newest == null) return new JSONObject().put("available", false);
    return new JSONObject().put("available", true).put("latitude", newest.getLatitude())
        .put("longitude", newest.getLongitude()).put("altitude", newest.getAltitude())
        .put("speed", newest.getSpeed()).put("bearing", newest.getBearing())
        .put("accuracy", newest.getAccuracy()).put("provider", newest.getProvider()).put("mock", newest.isMock());
  }

  private static JSONObject locationSet(JSONObject payload) throws Exception {
    LocationManager manager = (LocationManager) context.getSystemService(Context.LOCATION_SERVICE);
    double latitude = payload.getDouble("latitude"), longitude = payload.getDouble("longitude");
    if (!Double.isFinite(latitude) || !Double.isFinite(longitude) || Math.abs(latitude) > 90 || Math.abs(longitude) > 180) {
      throw new IllegalArgumentException("Invalid location");
    }
    ProviderProperties properties = new ProviderProperties.Builder().setHasAltitudeSupport(true)
        .setHasSpeedSupport(true).setHasBearingSupport(true).setPowerUsage(ProviderProperties.POWER_USAGE_LOW)
        .setAccuracy(ProviderProperties.ACCURACY_FINE).build();
    // This dedicated provider does not replace GPS/network hardware providers.
    String provider = "kiloray";
    manager.addTestProvider(provider, properties);
    manager.setTestProviderEnabled(provider, true);
    Location location = new Location(provider);
    location.setLatitude(latitude); location.setLongitude(longitude);
    location.setAltitude(payload.optDouble("altitude", 0));
    location.setSpeed((float) payload.optDouble("speed", 0));
    location.setBearing((float) payload.optDouble("bearing", 0));
    location.setAccuracy((float) payload.optDouble("horizontalAccuracyMeters", 5));
    location.setTime(System.currentTimeMillis()); location.setElapsedRealtimeNanos(android.os.SystemClock.elapsedRealtimeNanos());
    manager.setTestProviderLocation(provider, location);
    return locationGet();
  }

  private static JSONObject simGet() throws Exception {
    Object phone = Class.forName("android.os.ServiceManager").getMethod("checkService", String.class).invoke(null, "phone");
    if (phone == null) return new JSONObject().put("available", false).put("reason", "telephony_service_absent");
    Class<?> initializer=Class.forName("android.telephony.TelephonyFrameworkInitializer");
    if(initializer.getMethod("getTelephonyServiceManager").invoke(null)==null) {
      Class<?> managerType=Class.forName("android.os.TelephonyServiceManager");
      initializer.getMethod("setTelephonyServiceManager",managerType).invoke(null,managerType.getConstructor().newInstance());
    }
    TelephonyManager manager = (TelephonyManager) context.getSystemService(Context.TELEPHONY_SERVICE);
    int sub = SubscriptionManager.getDefaultSubscriptionId();
    TelephonyManager selected = manager.createForSubscriptionId(sub);
    int state=selected.getSimState();boolean ready=sub>=0 && (state==TelephonyManager.SIM_STATE_READY||state==10);
    String number=selected.getLine1Number();
    return new JSONObject().put("available", ready).put("telephony_service",true).put("sim_ready",ready)
        .put("subId", sub).put("simState",state).put("number",number==null?JSONObject.NULL:number)
        .put("country", selected.getSimCountryIso());
  }

  private static Object clipboardService() throws Exception {
    Object binder = Class.forName("android.os.ServiceManager").getMethod("getService", String.class).invoke(null, "clipboard");
    if (binder == null) throw new IllegalStateException("Clipboard service unavailable");
    return Class.forName("android.content.IClipboard$Stub").getMethod("asInterface", android.os.IBinder.class).invoke(null, binder);
  }

  private static Object invokeClipboard(Object svc, String name, ClipData clip) throws Exception {
    String pkg = android.os.Process.myUid() == 2000 ? "com.android.shell" : context.getOpPackageName();
    Class<?> c = svc.getClass();
    for (java.lang.reflect.Method m : c.getMethods()) {
      if (!m.getName().equals(name)) continue;
      Class<?>[] pt = m.getParameterTypes();
      if (clip != null) {
        if (pt.length == 5 && pt[0] == ClipData.class && pt[1] == String.class && pt[2] == String.class && pt[3] == int.class && pt[4] == int.class)
          return m.invoke(svc, clip, pkg, null, 0, 0);
        if (pt.length == 4 && pt[0] == ClipData.class && pt[1] == String.class && pt[2] == String.class && pt[3] == int.class)
          return m.invoke(svc, clip, pkg, null, 0);
        if (pt.length == 3 && pt[0] == ClipData.class && pt[1] == String.class && pt[2] == int.class)
          return m.invoke(svc, clip, pkg, 0);
      } else {
        if (pt.length == 4 && pt[0] == String.class && pt[1] == String.class && pt[2] == int.class && pt[3] == int.class)
          return m.invoke(svc, pkg, null, 0, 0);
        if (pt.length == 3 && pt[0] == String.class && pt[1] == String.class && pt[2] == int.class)
          return m.invoke(svc, pkg, null, 0);
        if (pt.length == 2 && pt[0] == String.class && pt[1] == int.class)
          return m.invoke(svc, pkg, 0);
      }
    }
    throw new NoSuchMethodException("IClipboard." + name);
  }

  private static JSONObject clipboardGet() throws Exception {
    ClipData clip = (ClipData) invokeClipboard(clipboardService(), "getPrimaryClip", null);
    String text = "";
    if (clip != null && clip.getItemCount() > 0) {
      CharSequence coerced = clip.getItemAt(0).coerceToText(context);
      text = coerced == null ? "" : coerced.toString();
    }
    return new JSONObject().put("text", text).put("length", text.length());
  }

  private static JSONObject clipboardSet(JSONObject payload) throws Exception {
    String text = payload.getString("text");
    if (text.length() > 65536) throw new IllegalArgumentException("Clipboard text too long");
    invokeClipboard(clipboardService(), "setPrimaryClip", ClipData.newPlainText("kiloray", text));
    JSONObject actual = clipboardGet();
    if (!text.equals(actual.getString("text"))) throw new IllegalStateException("Clipboard readback mismatch");
    return actual;
  }

  private static boolean clipboardClear() throws Exception {
    try { invokeClipboard(clipboardService(), "clearPrimaryClip", null); }
    catch (NoSuchMethodException e) { invokeClipboard(clipboardService(), "setPrimaryClip", ClipData.newPlainText("kiloray", "")); }
    return clipboardGet().getString("text").isEmpty();
  }

  private static JSONObject wallpaperSet(JSONObject payload) throws Exception {
    byte[] bytes = Base64.getDecoder().decode(payload.getString("image_base64"));
    Bitmap bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
    if (bitmap == null) throw new IllegalArgumentException("Wallpaper image could not be decoded");
    WallpaperManager manager = WallpaperManager.getInstance(context);
    manager.setBitmap(bitmap);
    int id = manager.getWallpaperId(WallpaperManager.FLAG_SYSTEM);
    return new JSONObject().put("wallpaper_id", id).put("width", bitmap.getWidth()).put("height", bitmap.getHeight());
  }

  private static boolean toastShow(JSONObject payload) throws Exception {
    String text = payload.getString("text");
    if (text.isEmpty() || text.length() > 1024) throw new IllegalArgumentException("Invalid toast text");
    final boolean longToast = "long".equals(payload.optString("duration", "short"));
    Toast toast = Toast.makeText(context, text, longToast ? Toast.LENGTH_LONG : Toast.LENGTH_SHORT);
    toast.show();
    // The toast window is rendered through this process' looper; keep it alive
    // for the full display duration, then quit so the receipt can be printed.
    final Looper looper = Looper.myLooper();
    new Handler(looper).postDelayed(new Runnable() { public void run() { looper.quitSafely(); } },
        longToast ? 4000 : 2500);
    Looper.loop();
    return true;
  }

  private static Bitmap drawableBitmap(Drawable drawable) {
    if (drawable instanceof BitmapDrawable) return ((BitmapDrawable) drawable).getBitmap();
    int width = Math.max(1, drawable.getIntrinsicWidth()), height = Math.max(1, drawable.getIntrinsicHeight());
    Bitmap bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
    Canvas canvas = new Canvas(bitmap);
    drawable.setBounds(0, 0, width, height);
    drawable.draw(canvas);
    return bitmap;
  }

  private static JSONObject imageCompress(JSONObject payload) throws Exception {
    byte[] bytes = Base64.getDecoder().decode(payload.getString("image_base64"));
    Bitmap bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
    if (bitmap == null) throw new IllegalArgumentException("Image could not be decoded");
    String format = payload.optString("format", "jpeg").toLowerCase(Locale.ROOT);
    Bitmap.CompressFormat target;
    if ("png".equals(format)) target = Bitmap.CompressFormat.PNG;
    else if ("webp".equals(format)) target = Bitmap.CompressFormat.WEBP;
    else if ("jpeg".equals(format) || "jpg".equals(format)) { target = Bitmap.CompressFormat.JPEG; format = "jpeg"; }
    else throw new IllegalArgumentException("Unsupported image format");
    int quality = payload.optInt("quality", 100);
    if (quality < 1 || quality > 100) throw new IllegalArgumentException("Invalid image quality");
    ByteArrayOutputStream output = new ByteArrayOutputStream();
    if (!bitmap.compress(target, quality, output)) throw new IllegalStateException("Image compression failed");
    return new JSONObject().put("image_base64", Base64.getEncoder().encodeToString(output.toByteArray()))
        .put("format", format).put("width", bitmap.getWidth()).put("height", bitmap.getHeight())
        .put("bytes", output.size());
  }

  // Read launcher entries in one binder query. A locale context never changes the user's settings.
  private static JSONObject launchers(JSONObject payload) throws Exception {
    PackageManager pm = context.createConfigurationContext(configuration()).getPackageManager();
    Intent intent = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
    Configuration zh = new Configuration();
    zh.setLocale(Locale.SIMPLIFIED_CHINESE);
    JSONArray apps = new JSONArray();
    java.util.Set<String> seen = new java.util.HashSet<>();
    int iconBudget = payload.optBoolean("icons") ? 2 * 1024 * 1024 : 0;
    for (android.content.pm.ResolveInfo info : pm.queryIntentActivities(intent, 0)) {
      android.content.pm.ActivityInfo activity = info.activityInfo;
      if (activity == null || !activity.exported || !activity.enabled || !activity.applicationInfo.enabled) continue;
      String pkg = activity.packageName;
      if (!seen.add(pkg)) continue;
      String label = pkg, chinese = "";
      try {
        label = info.loadLabel(pm).toString().trim();
        int id = info.labelRes != 0 ? info.labelRes : activity.labelRes;
        if (id == 0 && activity.nonLocalizedLabel == null) id = activity.applicationInfo.labelRes;
        if (id != 0) {
          Context localized = context.createPackageContext(pkg, 0).createConfigurationContext(zh);
          chinese = localized.getText(id).toString().trim();
        }
      } catch (Exception ignored) { /* An app may disappear or lack localized resources. */ }
      JSONObject entry = new JSONObject().put("package_name", pkg).put("label", label).put("zh_label", chinese);
      if (iconBudget > 0) {
        try {
          Drawable icon = info.loadIcon(pm);
          Bitmap bitmap = Bitmap.createBitmap(48, 48, Bitmap.Config.ARGB_8888);
          icon.setBounds(0, 0, 48, 48);
          icon.draw(new Canvas(bitmap));
          ByteArrayOutputStream out = new ByteArrayOutputStream();
          bitmap.compress(Bitmap.CompressFormat.PNG, 100, out);
          String png = Base64.getEncoder().encodeToString(out.toByteArray());
          if (png.length() <= iconBudget) {
            entry.put("icon", png);
            iconBudget -= png.length();
          }
        } catch (RuntimeException ignored) { /* Keep the launchable entry even without artwork. */ }
      }
      apps.put(entry);
    }
    return new JSONObject().put("apps", apps);
  }

  private static JSONObject packageIcon(JSONObject payload) throws Exception {
    String name = payload.getString("package_name");
    PackageManager packages = context.getPackageManager();
    Drawable drawable = packages.getApplicationIcon(name);
    Bitmap bitmap = drawableBitmap(drawable);
    ByteArrayOutputStream output = new ByteArrayOutputStream();
    bitmap.compress(Bitmap.CompressFormat.PNG, 100, output);
    return new JSONObject().put("image_base64", Base64.getEncoder().encodeToString(output.toByteArray()))
        .put("format", "png").put("width", bitmap.getWidth()).put("height", bitmap.getHeight());
  }

  private static JSONObject accountList(JSONObject payload) throws Exception {
    AccountManager manager = AccountManager.get(context);
    String type = payload.optString("type", "");
    Account[] accounts = type.isEmpty() ? manager.getAccounts() : manager.getAccountsByType(type);
    JSONArray values = new JSONArray();
    for (Account account : accounts) values.put(new JSONObject().put("name", account.name).put("type", account.type));
    return new JSONObject().put("count", values.length()).put("accounts", values);
  }

  private static JSONObject accountAdd(JSONObject payload) throws Exception {
    String name = payload.getString("name"), type = payload.getString("type");
    if (name.isEmpty() || name.length() > 256 || type.isEmpty() || type.length() > 256) {
      throw new IllegalArgumentException("Invalid account name/type");
    }
    AccountManager manager = AccountManager.get(context);
    boolean authenticator = false;
    for (AuthenticatorDescription description : manager.getAuthenticatorTypes()) {
      if (type.equals(description.type)) { authenticator = true; break; }
    }
    if (!authenticator) throw new IllegalStateException("No authenticator installed for account type " + type);
    Account account = new Account(name, type);
    Bundle userData = new Bundle();
    JSONObject extra = payload.optJSONObject("user_data");
    if (extra != null) {
      java.util.Iterator<String> keys = extra.keys();
      while (keys.hasNext()) { String key = keys.next(); userData.putString(key, extra.optString(key)); }
    }
    if (!manager.addAccountExplicitly(account, payload.optString("password", null), userData)) {
      throw new IllegalStateException("Account already exists or was rejected");
    }
    return new JSONObject().put("name", name).put("type", type);
  }

  private static JSONObject accountDelete(JSONObject payload) throws Exception {
    String name = payload.getString("name"), type = payload.getString("type");
    AccountManager manager = AccountManager.get(context);
    Account target = null;
    for (Account account : manager.getAccountsByType(type)) if (account.name.equals(name)) { target = account; break; }
    if (target == null) throw new IllegalArgumentException("Account not found");
    if (!manager.removeAccountExplicitly(target)) throw new IllegalStateException("Account removal was rejected");
    return new JSONObject().put("name", name).put("type", type);
  }

  private static Object taskService() throws Exception {
    return Class.forName("android.app.ActivityTaskManager").getMethod("getService").invoke(null);
  }

  private static JSONArray taskList(JSONObject payload) throws Exception {
    int max = payload.optInt("max_num", 20);
    if (max < 1 || max > 200) throw new IllegalArgumentException("Invalid max_num");
    Object service = taskService();
    java.util.List<?> tasks = (java.util.List<?>) Class.forName("android.app.IActivityTaskManager")
        .getMethod("getRecentTasks", int.class, int.class, int.class).invoke(service, max, 0, 0);
    JSONArray values = new JSONArray();
    for (Object task : tasks) {
      Class<?> type = task.getClass();
      Intent base = (Intent) type.getField("baseIntent").get(task);
      android.content.ComponentName top = (android.content.ComponentName) type.getField("topActivity").get(task);
      android.content.ComponentName baseComponent = base.getComponent();
      String basePackage = baseComponent != null ? baseComponent.getPackageName() : base.getPackage();
      String baseClass = baseComponent != null ? baseComponent.getClassName() : "";
      values.put(new JSONObject()
          .put("task_id", type.getField("taskId").getInt(task))
          .put("base_package_name", basePackage == null ? "" : basePackage)
          .put("base_class_name", baseClass == null ? "" : baseClass)
          .put("top_package_name", top == null ? "" : top.getPackageName())
          .put("top_class_name", top == null ? "" : top.getClassName())
          .put("num_activities", type.getField("numActivities").getInt(task))
          .put("last_active_time", type.getField("lastActiveTime").getLong(task)));
    }
    return values;
  }

  private static boolean taskRemove(JSONObject payload) throws Exception {
    int taskId = payload.getInt("task_id");
    Object service = taskService();
    return (Boolean) Class.forName("android.app.IActivityTaskManager")
        .getMethod("removeTask", int.class).invoke(service, taskId);
  }

  private static boolean taskMoveToFront(JSONObject payload) throws Exception {
    int taskId = payload.getInt("task_id");
    Object service = taskService();
    for (Method method : Class.forName("android.app.IActivityTaskManager").getMethods()) {
      if ("moveTaskToFront".equals(method.getName()) && method.getParameterTypes().length == 3) {
        method.invoke(service, taskId, 0, null);
        return true;
      }
    }
    throw new IllegalStateException("moveTaskToFront is unavailable on this platform");
  }

  private static JSONArray processList() throws Exception {
    ActivityManager manager = (ActivityManager) context.getSystemService(Context.ACTIVITY_SERVICE);
    JSONArray values = new JSONArray();
    java.util.List<ActivityManager.RunningAppProcessInfo> processes = manager.getRunningAppProcesses();
    if (processes != null) {
      for (ActivityManager.RunningAppProcessInfo process : processes) {
        JSONArray packages = new JSONArray();
        if (process.pkgList != null) for (String name : process.pkgList) packages.put(name);
        values.put(new JSONObject().put("process_name", process.processName).put("pid", process.pid)
            .put("uid", process.uid).put("package_names", packages).put("importance", process.importance));
      }
    }
    return values;
  }

  private static int volumeStream(String name) {
    if ("music".equals(name)) return AudioManager.STREAM_MUSIC;
    if ("voice_call".equals(name)) return AudioManager.STREAM_VOICE_CALL;
    if ("ring".equals(name)) return AudioManager.STREAM_RING;
    if ("alarm".equals(name)) return AudioManager.STREAM_ALARM;
    if ("notification".equals(name)) return AudioManager.STREAM_NOTIFICATION;
    throw new IllegalArgumentException("Unknown stream_type");
  }

  private static JSONObject volumeGet() throws Exception {
    AudioManager manager = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
    JSONObject result = new JSONObject();
    for (String name : new String[]{"music", "voice_call", "ring", "alarm", "notification"}) {
      int stream = volumeStream(name);
      result.put(name, new JSONObject().put("current", manager.getStreamVolume(stream))
          .put("max", manager.getStreamMaxVolume(stream)));
    }
    return result.put("is_mute", manager.isStreamMute(AudioManager.STREAM_MUSIC));
  }

  private static JSONObject volumeSet(JSONObject payload) throws Exception {
    String name = payload.getString("stream_type");
    int stream = volumeStream(name), volume = payload.getInt("volume");
    AudioManager manager = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
    if (volume < 0 || volume > manager.getStreamMaxVolume(stream)) throw new IllegalArgumentException("Volume out of range");
    manager.setStreamVolume(stream, volume, payload.optBoolean("show_ui", true) ? AudioManager.FLAG_SHOW_UI : 0);
    if (manager.getStreamVolume(stream) != volume) throw new IllegalStateException("Volume readback mismatch");
    return new JSONObject().put("stream_type", name).put("volume", volume);
  }

  private static JSONObject volumeMute(JSONObject payload) throws Exception {
    boolean mute = payload.getBoolean("mute");
    AudioManager manager = (AudioManager) context.getSystemService(Context.AUDIO_SERVICE);
    manager.adjustStreamVolume(AudioManager.STREAM_MUSIC,
        mute ? AudioManager.ADJUST_MUTE : AudioManager.ADJUST_UNMUTE, 0);
    if (manager.isStreamMute(AudioManager.STREAM_MUSIC) != mute) throw new IllegalStateException("Mute readback mismatch");
    return new JSONObject().put("mute", mute);
  }

  private static byte[] smsDeliverPdu(String sender, String body, long date) {
    // GSM 03.40 SMS-DELIVER with UCS2 user data; no SMSC address (00).
    ByteArrayOutputStream pdu = new ByteArrayOutputStream();
    pdu.write(0x00); // SMSC length: none
    pdu.write(0x04); // TP-MTI=SMS-DELIVER, TP-MMS=more messages
    boolean international = sender.startsWith("+");
    String digits = sender.replaceAll("[^0-9]", "");
    pdu.write(international ? 0x91 : 0x81);
    pdu.write(digits.length());
    for (int i = 0; i < digits.length(); i += 2) {
      int low = digits.charAt(i) - '0';
      int high = i + 1 < digits.length() ? digits.charAt(i + 1) - '0' : 0x0F;
      pdu.write((high << 4) | low);
    }
    pdu.write(0x00); // TP-PID
    pdu.write(0x08); // TP-DCS: UCS2
    java.util.Calendar calendar = java.util.Calendar.getInstance(java.util.TimeZone.getDefault());
    calendar.setTimeInMillis(date);
    int[] fields = {calendar.get(java.util.Calendar.YEAR) % 100, calendar.get(java.util.Calendar.MONTH) + 1,
        calendar.get(java.util.Calendar.DAY_OF_MONTH), calendar.get(java.util.Calendar.HOUR_OF_DAY),
        calendar.get(java.util.Calendar.MINUTE), calendar.get(java.util.Calendar.SECOND)};
    for (int value : fields) {
      int tens = value / 10, units = value % 10;
      pdu.write((units << 4) | tens);
    }
    int timezone = (calendar.get(java.util.Calendar.ZONE_OFFSET) + calendar.get(java.util.Calendar.DST_OFFSET)) / 900000;
    boolean negative = timezone < 0; timezone = Math.abs(timezone);
    pdu.write(((timezone % 10) << 4) | (timezone / 10) | (negative ? 0x08 : 0));
    byte[] text = body.getBytes(StandardCharsets.UTF_16BE);
    pdu.write(text.length);
    pdu.write(text, 0, text.length);
    return pdu.toByteArray();
  }

  private static boolean smsDeliver(JSONObject payload) throws Exception {
    String sender = payload.getString("sender"), body = payload.getString("body");
    if (!sender.matches("\\+?[0-9]{2,20}") || body.isEmpty() || body.length() > 4096) {
      throw new IllegalArgumentException("Invalid sender/body");
    }
    long date = System.currentTimeMillis();
    byte[] pdu = smsDeliverPdu(sender, body, date);
    Intent intent = new Intent("android.provider.Telephony.SMS_RECEIVED");
    intent.putExtra("format", "3gpp");
    intent.putExtra("pdus", new Object[]{pdu});
    intent.addFlags(Intent.FLAG_INCLUDE_STOPPED_PACKAGES);
    context.sendBroadcast(intent);
    ContentValues values = new ContentValues();
    values.put("address", sender); values.put("body", body); values.put("date", date);
    values.put("type", 1); values.put("read", 0); values.put("seen", 0);
    context.getContentResolver().insert(android.net.Uri.parse("content://sms/inbox"), values);
    return true;
  }

  private static JSONObject mediaScan(JSONObject payload) throws Exception {
    JSONArray paths = payload.getJSONArray("paths"), types = payload.optJSONArray("mime_types");
    if (paths.length() < 1 || paths.length() > 64) throw new IllegalArgumentException("Invalid scan batch");
    final String[] pathArray = new String[paths.length()];
    String[] typeArray = types == null ? null : new String[paths.length()];
    for (int i = 0; i < paths.length(); i++) {
      pathArray[i] = paths.getString(i);
      if (typeArray != null) typeArray[i] = types.optString(i, null);
    }
    final CountDownLatch done = new CountDownLatch(pathArray.length);
    MediaScannerConnection.scanFile(context, pathArray, typeArray,
        new MediaScannerConnection.OnScanCompletedListener() {
          public void onScanCompleted(String path, android.net.Uri uri) { done.countDown(); }
        });
    done.await(15, TimeUnit.SECONDS);
    return new JSONObject().put("scanned", pathArray.length);
  }

  private static JSONObject displayInfo() throws Exception {
    android.view.WindowManager window = (android.view.WindowManager) context.getSystemService(Context.WINDOW_SERVICE);
    android.view.Display display = window.getDefaultDisplay();
    android.util.DisplayMetrics metrics = new android.util.DisplayMetrics();
    display.getMetrics(metrics);
    return new JSONObject().put("width", metrics.widthPixels).put("height", metrics.heightPixels)
        .put("rotation", display.getRotation())
        .put("orientation", context.getResources().getConfiguration().orientation);
  }

  public static void main(String[] args) {
    JSONObject response = new JSONObject();
    try {
      if (args.length != 2) throw new IllegalArgumentException("Invalid bridge request");
      Looper.prepareMainLooper();
      Class<?> activityThread = Class.forName("android.app.ActivityThread");
      Object system = activityThread.getMethod("systemMain").invoke(null);
      context = (Context) activityThread.getMethod("getSystemContext").invoke(system);
      if (android.os.Process.myUid() == 2000) {
        context = context.createPackageContext("com.android.shell", Context.CONTEXT_IGNORE_SECURITY);
      }
      String rawPayload;
      if (args[1].startsWith("@")) {
        java.io.File payloadFile = new java.io.File(args[1].substring(1));
        java.io.FileInputStream fis = new java.io.FileInputStream(payloadFile);
        java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int read;
        while ((read = fis.read(buf)) != -1) bos.write(buf, 0, read);
        fis.close();
        rawPayload = new String(bos.toByteArray(), "UTF-8");
      } else {
        rawPayload = new String(Base64.getDecoder().decode(args[1]), "UTF-8");
      }
      JSONObject payload = new JSONObject(rawPayload);
      Object result;
      switch (args[0]) {
        case "locale.get": result = localeGet(); break;
        case "locale.set": result = localeSet(payload); break;
        case "locale.list": {
          JSONArray locales = new JSONArray();
          for (Locale locale : Locale.getAvailableLocales()) {
            if (!locale.getLanguage().isEmpty()) locales.put(new JSONObject().put("locale", locale.toLanguageTag())
                .put("language", locale.getLanguage()).put("country", locale.getCountry())
                .put("display_name", locale.getDisplayName()));
          }
          result = locales; break;
        }
        case "sensor.list": result = sensorList(); break;
        case "sensor.get": result = sensorRead(payload); break;
        case "sensor.set": result = sensorSet(payload); break;
        case "sensor.capabilities": {
          JSONArray sensors=sensorList();boolean nativeControl=false;
          try {nativeControl="KILORAY_SENSOR_HAL 1 18".equals(sensorControl("WHO"));}catch(Exception ignored){}
          result=new JSONObject().put("native_control",nativeControl).put("sensor_count",sensors.length())
              .put("can_inject",nativeControl&&sensors.length()>0).put("sensors",sensors);break;
        }
        case "location.get": result = locationGet(); break;
        case "location.set": result = locationSet(payload); break;
        case "location.clear": ((LocationManager) context.getSystemService(Context.LOCATION_SERVICE)).removeTestProvider("kiloray"); result = true; break;
        case "sim.get": result = simGet(); break;
        case "clipboard.get": result = clipboardGet(); break;
        case "clipboard.set": result = clipboardSet(payload); break;
        case "clipboard.clear": result = clipboardClear(); break;
        case "wallpaper.set": result = wallpaperSet(payload); break;
        case "toast.show": result = toastShow(payload); break;
        case "image.compress": result = imageCompress(payload); break;
        case "package.launchers": result = launchers(payload); break;
        case "package.icon": result = packageIcon(payload); break;
        case "account.list": result = accountList(payload); break;
        case "account.add": result = accountAdd(payload); break;
        case "account.delete": result = accountDelete(payload); break;
        case "task.list": result = taskList(payload); break;
        case "task.remove": result = taskRemove(payload); break;
        case "task.move_to_front": result = taskMoveToFront(payload); break;
        case "process.list": result = processList(); break;
        case "media.get_volume": result = volumeGet(); break;
        case "media.set_volume": result = volumeSet(payload); break;
        case "media.mute": result = volumeMute(payload); break;
        case "sms.deliver": result = smsDeliver(payload); break;
        case "media.scan": result = mediaScan(payload); break;
        case "display.info": result = displayInfo(); break;
        default: throw new IllegalArgumentException("Unknown bridge operation");
      }
      response.put("code", 200).put("data", result);
    } catch (Throwable error) {
      try {
        Throwable cause = error;
        while (cause.getCause() != null) cause = cause.getCause();
        response.put("code", cause instanceof IllegalArgumentException ? 400 : 503)
            .put("data", JSONObject.NULL).put("error_type", cause.getClass().getSimpleName());
      } catch (Exception ignored) { }
    }
    System.out.println("__KILORAY_FRAMEWORK__" + response.toString());
    System.exit(0);
  }
}
