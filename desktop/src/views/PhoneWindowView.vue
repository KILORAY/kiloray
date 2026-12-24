<template>
  <div class="phone-shell">
    <header class="phone-bar drag-region">
      <div class="bar-left" :aria-label="deviceName">
        <span class="name-start">{{ nameStart }}</span><span class="name-end">{{ nameEnd }}</span>
      </div>
      <div class="bar-right no-drag" role="group" :aria-label="$t('投屏控制')">
        <button v-if="syncTargets.length || groupSummary.total" :aria-pressed="syncEnabled" :title="groupSummary.total ? `${groupSummary.connected}/${groupSummary.total}` : ''" :aria-label="$t('同步到 {count} 台设备', { count: syncTargets.length + groupSummary.total })" @click="syncEnabled = !syncEnabled">
          <Radio :size="16" />
        </button>
        <button v-if="!isIos" :aria-pressed="stats.muted" :aria-label="$t('静音')" :disabled="!stats.audioConnected" @click="toggleMute">
          <VolumeX v-if="stats.muted || !stats.audioConnected" :size="16" />
          <Volume2 v-else :size="16" />
        </button>
        <button :aria-label="$t('窗口置顶')" :aria-pressed="pinned" @click="togglePin"><Pin :size="16" /></button>
        <button :aria-label="$t('保存截图')" :disabled="isIos && !stats.connected" @click="saveScreenshot"><Camera :size="16" /></button>
        <button :aria-label="recording ? $t('停止并保存 MP4') : $t('录制 MP4')" :aria-pressed="recording" :disabled="saving || (!stats.connected && !recording) || (isIos && !iosUseH264)"
            :class="{ recording }" @click="recording ? stopRecording() : beginRecording()">
          <LoaderCircle v-if="saving" class="loading" :size="15" />
          <Square v-else-if="recording" :size="13" fill="currentColor" /><CircleDot v-else :size="16" />
        </button>
        <button :aria-label="$t('投屏画质')" aria-haspopup="dialog" @click="openScdModal"><Gauge :size="16" /></button>
        <button v-if="!isIos" :aria-label="$t('工具栏')" :aria-expanded="drawerOpen" aria-controls="phone-tools" @click="drawerOpen = !drawerOpen">
          <PanelRight :size="16" />
        </button>
      </div>
    </header>

    <div class="phone-body">
      <div class="stage" @dragover.prevent="dragHover = true" @dragleave.prevent="dragHover = false" @drop.prevent="onDropFiles">
        <div class="canvas-frame" :style="{ '--video-ratio': video.width / video.height }">
          <canvas
            v-if="isIos && iosUseH264"
            ref="iosCanvasEl"
            class="video-canvas"
            style="object-fit: contain; touch-action: none; cursor: pointer"
            :aria-label="$t('iOS 云机 H.264 投屏画面')"
            @pointerdown="onIosPointerDown"
            @pointermove="onIosPointerMove"
            @pointerup="onIosPointerUp"
            @pointercancel="onIosPointerUp"
          />
          <img
            v-else-if="isIos && iosStreamSrc"
            ref="iosImgEl"
            @load="iosImageLoaded"
            @error="retryIosImage"
            :src="iosStreamSrc"
            class="video-canvas"
            style="object-fit: contain; touch-action: none; cursor: pointer"
            :alt="$t('iOS 云机投屏画面')"
            draggable="false"
            @pointerdown="onIosPointerDown"
            @pointermove="onIosPointerMove"
            @pointerup="onIosPointerUp"
            @pointercancel="onIosPointerUp"
          />
          <canvas
            v-else-if="!isIos"
            ref="canvasEl"
            tabindex="0"
            class="video-canvas" :class="{ dragging: isDragging, 'drop-active': dragHover }" :aria-label="$t('Android 云机投屏画面')"
            @mousedown="onMouseDown"
            @mousemove="onMouseMove"
            @mouseup="onMouseUp"
            @mouseleave="onMouseUp"
            @wheel.prevent="onWheel"
            @touchstart="onTouch"
            @touchmove="onTouch"
            @touchend="onTouch"
            @touchcancel="endPinch"
            @copy.prevent="syncClipboard('c')"
            @paste.prevent="syncClipboard('v')"
            @keydown="onCanvasKeyDown"
          />
          <output v-if="recording" class="recording-time"><i />{{ duration }}</output>
          <div v-if="dragHover" class="stage-overlay">
            <span><Download :size="28" :aria-label="$t('放置文件')" /></span>
          </div>
          <div v-else-if="stats.error || connectionError" class="stage-overlay" role="alert">
            <span>{{ stats.error || connectionError }}</span>
            <button class="primary sm" :aria-label="$t('重新连接')" @click="connectStream()"><RefreshCw :size="16" /></button>
          </div>
          <div v-else-if="!stats.connected" class="stage-overlay" role="status">
            <LoaderCircle class="loading" :size="20" />
            <span class="sr-only">{{ statusText }}</span>
          </div>
        </div>

        <!-- Bottom Android Navigation & Hardware Controls -->
        <div class="nav-strip drag-region">
          <div class="nav-group" role="group" :aria-label="isIos ? $t('iOS 导航') : $t('Android 导航')">
            <button v-if="!isIos" :aria-label="$t('返回')" @click="sendAndroidKey(4)"><ArrowLeft :size="16" /></button>
            <button :aria-label="$t('主页')" @click="sendAndroidKey(3)"><Circle :size="15" /></button>
            <button :aria-label="isIos ? $t('控制中心') : $t('多任务')" @click="sendAndroidKey(187)"><PanelTop v-if="isIos" :size="15" /><Square v-else :size="14" /></button>
          </div>
          <div class="nav-group" role="group" :aria-label="$t('设备控制')">
            <button :aria-label="$t('减小音量')" @click="sendAndroidKey(25)"><Volume1 :size="16" /></button>
            <button :aria-label="$t('增大音量')" @click="sendAndroidKey(24)"><Volume2 :size="16" /></button>
            <button :aria-label="$t('电源与唤醒')" @click="sendAndroidKey(26)"><Power :size="16" /></button>
          </div>
          <div class="nav-group" role="group" :aria-label="$t('画面控制')">
            <button v-if="!isIos" :aria-label="$t('旋转屏幕')" :disabled="!stats.connected" @click="rotateScreen"><RotateCw :size="16" /></button>
            <button :aria-label="$t('重连投屏')" @click="connectStream()"><RefreshCw :size="15" /></button>
          </div>
        </div>
      </div>

      <!-- Device Simulation & Tools Drawer -->
      <aside v-if="drawerOpen" id="phone-tools" class="drawer" :aria-label="$t('云机工具')" @keydown.esc="drawerOpen = false">
        <div class="drawer-tabs" role="group" :aria-label="$t('选择工具')">
          <button v-for="tab in tabs" :key="tab.id" :aria-pressed="activeTab === tab.id" :aria-label="$t(tab.label)" @click="activeTab = tab.id">
            <component :is="tab.icon" :size="16" />
          </button>
        </div>

        <div class="drawer-body">
          <h2>{{ $t(tabs.find(tab => tab.id === activeTab)?.label || '') }}</h2>
          <!-- Tab 1: Clipboard & Text -->
          <template v-if="activeTab === 'input'">
            <div class="field">
              <label>{{ $t('窗口大小') }} · {{ video.width }} × {{ video.height }}</label>
              <div class="row">
                <button class="sm" @click="resizeWindow('compact')">{{ $t('紧凑') }}</button>
                <button class="sm" @click="resizeWindow('regular')">{{ $t('标准') }}</button>
                <button class="sm" @click="resizeWindow('fit')">{{ $t('适合屏幕') }}</button>
              </div>
            </div>
            <div class="field">
              <label>{{ $t('云机文字与图标') }}</label>
              <div class="row">
                <button class="sm" :disabled="adjusting || !stats.connected" @click="adjustDensity(400)">{{ $t('小') }}</button>
                <button class="sm" :disabled="adjusting || !stats.connected" @click="adjustDensity(384)">{{ $t('适中') }}</button>
                <button class="sm" :disabled="adjusting || !stats.connected" @click="adjustDensity(0)">{{ $t('恢复默认') }}</button>
              </div>
              <small role="status">{{ densityNote || $t('会调整 Android 显示密度，当前应用可能重新布局') }}</small>
            </div>
            <div class="field">
              <label>{{ $t('文本') }}</label>
              <div class="row">
                <input v-model="textInput" :placeholder="$t('输入内容…')" @keydown.enter="injectText" />
                <button class="primary sm" style="flex:0 0 auto" @click="injectText">{{ $t('发送') }}</button>
              </div>
            </div>
            <div class="field">
              <label>{{ $t('云机剪贴板') }}</label>
              <textarea v-model="clipText" rows="3" :placeholder="$t('剪贴板内容…')"></textarea>
              <div class="row" style="margin-top:6px">
                <button class="sm" @click="readClip">{{ $t('读取云机') }}</button>
                <button class="sm primary" @click="writeClip">{{ $t('写入云机') }}</button>
              </div>
            </div>
            <div class="field">
              <label>{{ $t('滚轮操作') }}</label>
              <div class="wheel-mode" role="group" :aria-label="$t('滚轮操作')">
                <button class="sm" :aria-pressed="!wheelZoom" @click="wheelZoom = false">{{ $t('滚动') }}</button>
                <button class="sm" :aria-pressed="wheelZoom" @click="wheelZoom = true">{{ $t('双指缩放') }}</button>
              </div>
            </div>
            <div class="field">
              <label>{{ $t('快速应用控制') }}</label>
              <div class="row">
                <button class="sm" @click="checkTopApp">{{ $t('查前台应用') }}</button>
                <button class="sm danger" @click="stopFrontApp">{{ $t('强停前台') }}</button>
              </div>
              <div v-if="topAppInfo" class="mono" style="font-size:11px;margin-top:6px;color:var(--muted)">{{ topAppInfo }}</div>
            </div>
          </template>

          <!-- Tab 2: Files & APK -->
          <template v-else-if="activeTab === 'files'">
            <div class="row">
              <button class="sm primary" @click="uploadLocalFile">{{ $t('上传文件') }}</button>
              <input ref="packagePicker" type="file" hidden multiple :accept="androidPackageAccept"
                @change="installLocalApk(readPackageSelection($event))" />
              <button class="sm" :disabled="installing" :aria-busy="installing" :title="androidPackageFormats"
                @click="packagePicker?.click()">
                <LoaderCircle v-if="installing" class="loading" :size="14" />{{ $t('安装应用') }}
              </button>
            </div>
            <div v-if="installError" class="install-error" role="alert">{{ installError }}</div>
            <div class="row" style="margin-top:6px">
              <input v-model.trim="exportPackage" :placeholder="$t('已安装应用的包名')" :aria-label="$t('导出应用包名')" />
              <button class="sm" :disabled="exporting || !exportPackage" @click="exportApk">{{ exporting ? $t('导出中…') : $t('导出应用') }}</button>
            </div>
            <div class="row" style="margin-top:6px">
              <input v-model="fileDir" class="mono" />
              <button class="sm" style="flex:0 0 auto" @click="listFiles">{{ $t('浏览') }}</button>
            </div>
            <div class="file-list">
              <div v-for="f in files" :key="f.name" class="file-row mono">
                <span class="ellipsis" style="flex:1">{{ f.is_dir ? '📁 ' : '' }}{{ f.name }}</span>
                <span style="color:var(--muted);margin-right:6px">{{ f.size ?? '' }}</span>
                <button v-if="!f.is_dir" class="ghost sm" style="padding:2px 5px" :title="$t('下载到本地')" @click="downloadRemoteFile(f.name)"><Download :size="12" /></button>
              </div>
            </div>
          </template>

          <!-- Tab 3: Battery -->
          <template v-else-if="activeTab === 'battery'">
            <button class="sm" @click="loadBattery">{{ $t('读取当前电池状态') }}</button>
            <div class="field"><label>{{ $t('电量') }} · {{ bat.level }}%</label><input type="range" min="1" max="100" v-model.number="bat.level" /></div>
            <div class="field"><label>{{ $t('温度 (0.1°C)') }} · {{ bat.temperature }}</label><input type="number" v-model.number="bat.temperature" /></div>
            <div class="field">
              <label>{{ $t('充电状态') }}</label>
              <select v-model.number="bat.status">
                <option :value="2">{{ $t('充电中 (2)') }}</option>
                <option :value="3">{{ $t('放电中 (3)') }}</option>
                <option :value="5">{{ $t('已充满 (5)') }}</option>
              </select>
            </div>
            <button class="primary sm" @click="applyBattery">{{ $t('应用电池参数') }}</button>
            <div v-if="batInfo" class="kv-card">
              <div class="kv-row"><span>{{ $t('当前电量') }}</span><b>{{ batInfo.level }}%</b></div>
              <div class="kv-row"><span>{{ $t('充放状态') }}</span><b>{{ batStatusLabel(batInfo.status) }}</b></div>
              <div class="kv-row"><span>{{ $t('电池温度') }}</span><b>{{ (batInfo.temperature / 10).toFixed(1) }} °C</b></div>
              <div class="kv-row"><span>{{ $t('电池接入') }}</span><b>{{ batInfo.present ? $t('正常') : $t('未接入') }}</b></div>
            </div>
          </template>

          <!-- Tab 4: 18 Sensors HAL -->
          <template v-else-if="activeTab === 'sensor'">
            <button class="sm" :disabled="sensorBusy" @click="loadSensors">{{ $t('刷新列表（{count}）', { count: sensors.length }) }}</button>
            <label class="field" v-if="sensors.length">{{ $t('传感器类型') }}
              <select v-model.number="sensorType" :disabled="sensorBusy" @change="readSensor()">
                <option v-for="s in sensorOptions" :key="s.type" :value="s.type">{{ s.label }}</option>
              </select>
            </label>
            <div v-if="sensorValues.length" class="sensor-grid" :class="{ single: fields.length === 1 }">
              <label class="field" v-for="(field, i) in fields" :key="sensorType + '-' + i">{{ $t(field) }}
                <input type="number" :step="sensorType === 19 ? 1 : 'any'" v-model.number="sensorValues[i]" :disabled="sensorBusy" />
              </label>
            </div>
            <small v-if="sensorValues.length && sensorIssue">{{ sensorIssueLabel(sensorIssue) }}</small>
            <div class="row" v-if="currentSensor">
              <button class="primary sm" :disabled="sensorBusy || !!sensorIssue" @click="injectSensor">{{ $t('注入并核对') }}</button>
              <button class="sm" :disabled="sensorBusy" @click="readSensor()">{{ $t('读回当前值') }}</button>
            </div>
            <div v-if="sensorOut" class="kv-card" role="status">
              <div class="kv-row" v-for="(line, idx) in sensorOut.split('\n')" :key="idx"><span>{{ idx === 0 ? $t('状态') : $t('读数') }}</span><b>{{ line }}</b></div>
            </div>
          </template>

          <!-- Tab 5: Contacts / SMS / Calllog / SIM -->
          <template v-else-if="activeTab === 'comm'">
            <div class="field">
              <label for="sim-number">{{ $t('虚拟 SIM 号码') }}</label>
              <div class="row">
                <input id="sim-number" v-model.trim="simPhone" :placeholder="$t('6 至 15 位号码')" type="tel" :disabled="simBusy" />
                <button class="primary sm" style="flex:none" :disabled="simBusy || !validPhone" @click="applySim">{{ $t('保存') }}</button>
              </div>
              <label class="row"><input type="checkbox" v-model="simRestart" :disabled="simBusy" />{{ $t('保存后重启这台云机') }}</label>
              <small role="status">{{ simInfo }}</small>
              <button class="sm" :disabled="simBusy" @click="readSim">{{ $t('读取当前 SIM') }}</button>
            </div>
            <div class="field">
              <label>{{ $t('添加联系人') }}</label>
              <div class="row">
                <input v-model="contactName" :placeholder="$t('姓名')" />
                <input v-model="contactPhone" :placeholder="$t('号码')" />
                <button class="sm" style="flex:0 0 auto" @click="addContact">{{ $t('添加') }}</button>
              </div>
            </div>
            <div class="field">
              <label>{{ $t('模拟收到短信') }}</label>
              <div class="row">
                <input v-model="smsFrom" :placeholder="$t('发件人')" />
                <input v-model="smsBody" :placeholder="$t('短信内容')" />
                <button class="sm" style="flex:0 0 auto" @click="receiveSms">{{ $t('注入') }}</button>
              </div>
            </div>
            <div class="row">
              <button class="sm" :class="{ primary: commKind === 'contact/list' }" @click="loadComm('contact/list')">{{ $t('查联系人') }}</button>
              <button class="sm" :class="{ primary: commKind === 'sms/list' }" @click="loadComm('sms/list')">{{ $t('查短信') }}</button>
              <button class="sm" :class="{ primary: commKind === 'calllog/list' }" @click="loadComm('calllog/list')">{{ $t('查通话记录') }}</button>
            </div>
            <div v-if="commStatus" class="kv-card">
              <div class="kv-row"><span>{{ commStatus }}</span><b>{{ $t('{count} 条', { count: commItems.length }) }}</b></div>
              <div v-for="(item, idx) in commItems" :key="idx" class="comm-row">
                <div class="comm-title">{{ item.title }}</div>
                <div class="comm-sub">{{ item.sub }}</div>
              </div>
              <div v-if="!commItems.length" class="comm-sub">{{ $t('暂无记录') }}</div>
            </div>
          </template>

          <!-- Tab 6: GPS -->
          <template v-else-if="activeTab === 'gps'">
            <div class="row" style="flex-wrap:wrap;gap:4px">
              <button class="sm" @click="setGpsPreset(34.0522, -118.2437)">{{ $t('洛杉矶') }}</button>
              <button class="sm" @click="setGpsPreset(40.7128, -74.006)">{{ $t('纽约') }}</button>
              <button class="sm" @click="setGpsPreset(35.6762, 139.6503)">{{ $t('东京') }}</button>
              <button class="sm" @click="setGpsPreset(31.2304, 121.4737)">{{ $t('上海') }}</button>
            </div>
            <div class="row">
              <div class="field"><label>{{ $t('纬度') }}</label><input type="number" step="0.0001" v-model.number="gps.lat" /></div>
              <div class="field"><label>{{ $t('经度') }}</label><input type="number" step="0.0001" v-model.number="gps.lon" /></div>
            </div>
            <div class="row">
              <button class="primary sm" @click="applyGps">{{ $t('注入经纬度') }}</button>
              <button class="sm" @click="readGps">{{ $t('读取当前位置') }}</button>
            </div>
            <div v-if="gpsInfo" class="kv-card">
              <div class="kv-row"><span>{{ $t('定位状态') }}</span><b>{{ gpsInfo.available ? $t('已定位') : $t('暂无位置') }}</b></div>
              <template v-if="gpsInfo.available">
                <div class="kv-row"><span>{{ $t('纬度 / 经度') }}</span><b>{{ Number(gpsInfo.latitude).toFixed(4) }}, {{ Number(gpsInfo.longitude).toFixed(4) }}</b></div>
                <div class="kv-row"><span>{{ $t('定位来源') }}</span><b>{{ gpsInfo.mock ? $t('模拟定位源') : (gpsInfo.provider || $t('系统定位')) }}</b></div>
              </template>
            </div>
          </template>

          <TestCameraControl v-else-if="activeTab === 'camera'" :host-ip="hostIp" :port="port" :db-id="dbId"
            :connected="stats.connected && !stats.error && !connectionError && route.fullPath === phonePath" />

          <!-- Realism & Anti-Detection -->
          <template v-else-if="activeTab === 'realism'">
            <div class="field">
              <label>{{ $t('传感器手持微抖动（加速度/陀螺仪/磁场）') }}</label>
              <div class="row">
                <button class="sm" :class="{ primary: !jitterEnabled }" @click="toggleJitter(true)">{{ $t('开启微抖动') }}</button>
                <button class="sm" :class="{ danger: jitterEnabled }" @click="toggleJitter(false)">{{ $t('停止') }}</button>
                <button class="sm" @click="loadJitterStatus">{{ $t('查状态') }}</button>
              </div>
              <div v-if="jitterInfo" class="mono" style="font-size:11px;color:var(--muted);margin-top:4px">{{ jitterInfo }}</div>
            </div>
            <div class="field">
              <label>{{ $t('Root (`su`) 对普通 App 隐藏') }}</label>
              <div class="row">
                <button class="sm primary" @click="setRootHide(true)">{{ $t('隐藏 su (0750)') }}</button>
                <button class="sm" @click="setRootHide(false)">{{ $t('恢复默认 (0755)') }}</button>
              </div>
              <div v-if="rootHideInfo" class="mono" style="font-size:11px;color:var(--muted);margin-top:4px">{{ rootHideInfo }}</div>
            </div>
            <div class="field">
              <label>{{ $t('应用隐藏管理 (pm hide)') }}</label>
              <div class="row">
                <input v-model="hidePkgInput" class="mono" :placeholder="$t('包名，如 com.android.gallery3d')" />
                <button class="sm primary" style="flex:0 0 auto" @click="applyAppHide(true)">{{ $t('隐藏') }}</button>
                <button class="sm" style="flex:0 0 auto" @click="applyAppHide(false)">{{ $t('恢复') }}</button>
              </div>
              <div class="row" style="margin-top:6px">
                <button class="sm" @click="loadHiddenApps">{{ $t('查看已隐藏应用 ({count})', { count: hiddenPkgs.length }) }}</button>
              </div>
              <pre v-if="hiddenPkgs.length" class="mono out-box">{{ hiddenPkgs.join('\n') }}</pre>
            </div>
            <div class="field">
              <label>{{ $t('出口 IP 与地区一致性检测') }}</label>
              <button class="sm primary" @click="checkIpGeo">{{ $t('检测当前云机出口 IP') }}</button>
              <div v-if="ipGeoInfo" class="kv-card">
                <div v-if="ipGeoInfo.error" class="comm-sub">{{ ipGeoInfo.error }}</div>
                <template v-else>
                  <div class="kv-row"><span>{{ $t('出口 IP') }}</span><b>{{ ipGeoInfo.ip }}</b></div>
                  <div class="kv-row"><span>{{ $t('国家 / 地区') }}</span><b>{{ ipGeoInfo.country }} ({{ ipGeoInfo.country_code }})</b></div>
                  <div class="kv-row"><span>{{ $t('城市') }}</span><b>{{ ipGeoInfo.region }} · {{ ipGeoInfo.city }}</b></div>
                  <div v-if="ipGeoInfo.latency_ms" class="kv-row"><span>{{ $t('探测延迟') }}</span><b>{{ Math.round(ipGeoInfo.latency_ms) }} ms</b></div>
                </template>
              </div>
            </div>
          </template>

          <!-- Shell -->
          <template v-else-if="activeTab === 'shell'">
            <div class="row">
              <input v-model="shellCmd" class="mono" :placeholder="$t('输入 Shell 命令…')" @keydown.enter="execShell" />
              <button class="primary sm" style="flex:0 0 auto" @click="execShell">{{ $t('执行') }}</button>
            </div>
            <pre class="mono out-box" style="max-height:460px">{{ shellOut }}</pre>
          </template>
        </div>
      </aside>
    </div>

    <!-- SCD Quality Modal -->
    <div v-if="scdOpen" class="modal-backdrop" v-dialog="() => scdOpen = false" @click.self="scdOpen = false">
      <div class="modal" style="width:min(420px,92vw)">
        <div class="modal-head"><span>{{ $t('投屏画质') }}</span></div>
        <div class="modal-body" :aria-busy="scdBusy" :inert="scdBusy">
          <div v-if="stats.connected" class="stream-stats">
            <output>{{ video.width }} × {{ video.height }} · {{ stats.fps }} FPS · {{ stats.codec.toUpperCase() }}</output>
            <output v-if="!isIos && stats.nextFrame" class="frame-time"
              :title="$t('最近 {count} 次触控到新帧绘制，可能包含无关动画', { count: stats.nextFrame.count })">
              <span>{{ $t('触控到下一帧') }}</span>
              <span>P50 {{ stats.nextFrame.p50 }} ms</span>
              <span>P95 {{ stats.nextFrame.p95 }} ms</span>
            </output>
          </div>
          <div class="row">
            <div class="field">
              <label>{{ $t('最大帧率 (FPS)') }}</label>
              <select v-model.number="scdForm.max_fps">
                <option :value="15">{{ $t('15 FPS (省资源)') }}</option>
                <option :value="30">{{ $t('30 FPS (流畅)') }}</option>
                <option :value="60">{{ $t('60 FPS (高刷)') }}</option>
              </select>
            </div>
            <div class="field">
              <label>{{ $t('视频码率') }}</label>
              <select v-model.number="scdForm.video_bit_rate">
                <option :value="1048576">1 Mbps</option>
                <option :value="2097152">{{ $t('2 Mbps (推荐)') }}</option>
                <option :value="4194304">{{ $t('4 Mbps (高清)') }}</option>
                <option :value="8388608">{{ $t('8 Mbps (极清)') }}</option>
              </select>
            </div>
          </div>
          <div class="field" v-if="!isIos && adaptiveStream">
            <label for="scd-max-size">{{ $t('投屏长边上限') }}</label>
            <select id="scd-max-size" v-model.number="scdForm.max_size">
              <option :value="4096">{{ $t('跟随窗口') }}</option>
              <option :value="640">{{ $t('640 px · 多开') }}</option>
              <option :value="480">{{ $t('480 px · 省资源') }}</option>
              <option v-if="![4096, 640, 480].includes(scdForm.max_size)" :value="scdForm.max_size">
                {{ scdForm.max_size }} px
              </option>
            </select>
          </div>
          <label v-if="!isIos" style="display:flex;align-items:center;gap:8px;cursor:pointer">
            <input type="checkbox" v-model="scdForm.audio" style="width:auto" /> {{ $t('开启 Opus 音频推流') }}
          </label>
        </div>
        <div class="modal-foot">
          <button @click="scdOpen = false">{{ $t('取消') }}</button>
          <button class="primary" :disabled="scdBusy" @click="applyScd">{{ $t('应用并重连') }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { t } from '@/i18n'
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  Pin, Camera, RotateCw, RefreshCw, PanelRight, PanelTop, ArrowLeft, Circle, CircleDot, Square,
  Volume2, Volume1, VolumeX, Power, Radio, Gauge, Download, LoaderCircle,
  Clipboard, Folder, Battery, Activity, MessageSquare, MapPin, Terminal, Video, ShieldCheck
} from 'lucide-vue-next'
import { sensorFields, sensorName, sensorError, matchesReading, type SensorInfo } from '@/sensors'
import TestCameraControl from '@/components/TestCameraControl.vue'
import { apiRequest, apiUploadFile, base64ToBlob, baseUrl, streamUrl, isRemoteHost } from '@/api/client'
import { androidPackageAccept, androidPackageFormats, installAndroidPackages, readPackageSelection, splitDroppedFiles } from '@/api/androidPackages'
import { useAppStore } from '@/stores/appStore'
import {
  ScrcpyPlayer, projectControl, encodeKeyEvent, encodeRotateEvent, encodeScrollEvent, encodeTextEvent, encodeTouchEvent,
  type StreamStats, type VideoSample
} from '@/stream/scrcpyStream'
import { GroupControlHub, type GroupHubSummary } from '@/stream/groupControl'
import { Pinch } from '@/stream/pinch'
import { watchStreamSize } from '@/stream/streamPolicy'

const route = useRoute()
const phonePath = route.fullPath
const store = useAppStore()

const hostIp = String(route.query.hostIp || '127.0.0.1')
const port = Number(route.query.port || 18182)
const dbId = String(route.query.dbId || '')
// Legacy windows only supplied the device ID.
const isIos = route.query.osType === 'ios' || (route.query.osType !== 'android' && dbId.startsWith('IOS'))
const iosImgEl = ref<HTMLImageElement | null>(null)
const iosCanvasEl = ref<HTMLCanvasElement | null>(null)
const iosUseH264 = ref(isIos && typeof VideoDecoder !== 'undefined')
const iosPanelBase = `${baseUrl(hostIp, port)}/ios_api/v1/panel/${encodeURIComponent(dbId)}`
const iosStreamSrc = ref('')
let iosFallbackTimer: number | undefined
let iosWs: WebSocket | null = null
let iosDecoder: VideoDecoder | null = null
let iosHasKey = false
let iosTs = 0
let iosPointerDown = false
const iosQueue: Array<{ subpath: string; body: Record<string, any> }> = []
let iosFlushing = false
async function flushIosQueue() {
  if (iosFlushing) return
  iosFlushing = true
  try {
    while (iosQueue.length > 0) {
      const item = iosQueue.shift()!
      try {
        await fetch(`${iosPanelBase}/${item.subpath}`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item.body)
        })
      } catch { /* ignore transient touch error */ }
    }
  } finally { iosFlushing = false }
}
function iosPost(subpath: string, body: Record<string, any>) {
  // Prefer ultra-low-latency WebSocket binary/JSON touch when H.264 WS is open!
  if (iosWs && iosWs.readyState === WebSocket.OPEN) {
    if (subpath === 'api/touch') iosWs.send(JSON.stringify({ t: 'touch', p: body.phase, x: body.x, y: body.y }))
    else if (subpath === 'api/key') iosWs.send(JSON.stringify({ t: 'key', name: body.name }))
    else if (subpath === 'api/swipe') iosWs.send(JSON.stringify({ t: 'swipe', x0: body.x0, y0: body.y0, x1: body.x1, y1: body.y1, d: body.duration }))
    return
  }
  if (subpath === 'api/touch' && body.phase === 1 && iosQueue.length > 0 &&
      iosQueue[iosQueue.length - 1].subpath === 'api/touch' && iosQueue[iosQueue.length - 1].body.phase === 1) {
    iosQueue[iosQueue.length - 1].body = body
  } else {
    iosQueue.push({ subpath, body })
  }
  void flushIosQueue()
}
function closeIosH264() {
  window.clearTimeout(iosFallbackTimer)
  iosPointerDown = false
  if (iosWs) {
    iosWs.onclose = iosWs.onmessage = iosWs.onerror = null
    try { iosWs.close() } catch {}
    iosWs = null
  }
  if (iosDecoder) { try { iosDecoder.close() } catch {} iosDecoder = null }
  iosHasKey = false
}
function iosImageLoaded() {
  if (!iosUseH264.value && iosImgEl.value?.naturalWidth) {
    window.clearTimeout(iosFallbackTimer)
    stats.value.connected = true
    stats.value.error = null
  }
}
function retryIosImage() {
  if (iosUseH264.value || !iosStreamSrc.value) return
  window.clearTimeout(iosFallbackTimer)
  iosStreamSrc.value = ''
  stats.value.connected = false
  retryTimer = window.setTimeout(() => void connectStream(), 2200)
}
function iosFallback(token: number) {
  if (token !== streamAttempt) return
  closeIosH264()
  stats.value.connected = false
  iosUseH264.value = false
  iosStreamSrc.value = iosPanelBase + '/stream.mjpg?t=' + token
  iosFallbackTimer = window.setTimeout(() => {
    if (iosImgEl.value?.naturalWidth) iosImageLoaded()
    else retryIosImage()
  }, 8000)
}
function iosCoords(e: PointerEvent) {
  const el = iosCanvasEl.value || iosImgEl.value
  if (!el) return [0.5, 0.5]
  const r = el.getBoundingClientRect()
  return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))]
}
function broadcastIosTouch(phase: 0 | 1 | 2, x: number, y: number) {
  if (!syncEnabled.value || !syncTargets.value.length) return
  const action = phase === 0 ? 0 : phase === 2 ? 1 : 2
  const pkt = encodeTouchEvent(action as 0 | 1 | 2, x * 1000, y * 1000, 1000, 1000)
  window.kilorayDesktop?.broadcastControl(syncTargets.value, Array.from(pkt))
}
function onIosPointerDown(e: PointerEvent) {
  e.preventDefault(); (e.currentTarget as HTMLElement)?.setPointerCapture?.(e.pointerId)
  iosPointerDown = true; const [x, y] = iosCoords(e); void iosPost('api/touch', { phase: 0, x, y })
  broadcastIosTouch(0, x, y)
}
let iosLastMoveAt = 0
function onIosPointerMove(e: PointerEvent) {
  if (!iosPointerDown) return
  const now = performance.now()
  if (now - iosLastMoveAt < 33) return
  iosLastMoveAt = now
  const [x, y] = iosCoords(e); void iosPost('api/touch', { phase: 1, x, y })
  broadcastIosTouch(1, x, y)
}
function onIosPointerUp(e: PointerEvent) {
  if (!iosPointerDown) return; iosPointerDown = false; const [x, y] = iosCoords(e); void iosPost('api/touch', { phase: 2, x, y })
  broadcastIosTouch(2, x, y)
}
const deviceName = String(route.query.name || dbId)
const nameChars = Array.from(deviceName)
const nameEnd = nameChars.length > 16 ? nameChars.splice(-6).join('') : ''
const nameStart = nameChars.join('')

const canvasEl = ref<HTMLCanvasElement | null>(null)
const drawerOpen = ref(!isIos && localStorage.getItem('phone.drawer') === 'open')
const wheelZoom = ref(localStorage.getItem('phone.wheel') === 'zoom')
watch(drawerOpen, open => localStorage.setItem('phone.drawer', open ? 'open' : 'closed'))
watch(wheelZoom, zoom => localStorage.setItem('phone.wheel', zoom ? 'zoom' : 'scroll'))
const pinned = ref(false)
const dragHover = ref(false)
const scdOpen = ref(false)
const adaptiveStream = ref(false)
const scdBusy = ref(false)
let scdRequest = 0
const scdForm = reactive({ max_size: 4096, max_fps: 30, video_bit_rate: 2097152, audio: true })
const syncTargets = ref<string[]>(
  String(route.query.syncTargets || '').split(',').map((s) => s.trim()).filter(Boolean)
)
const groupSummary = ref<GroupHubSummary>({ total: 0, connected: 0, reconnecting: 0, failed: 0, followers: [] })
const syncEnabled = ref(syncTargets.value.length > 0)
let groupHub: GroupControlHub | null = null
let unsubFollowers: (() => void) | undefined
const activeTab = ref('input')
const statusText = ref(t('连接中…'))
const connectionError = ref('')
const video = ref({ width: Number(route.query.width) || 480, height: Number(route.query.height) || 854 })
const nativeLongEdge = Math.max(Number(route.query.width), Number(route.query.height))
const stats = ref<StreamStats>({ connected: false, touchConnected: false, touchReconnecting: false, audioConnected: false, muted: false, width: 480, height: 854, codec: 'h264', fps: 0, packets: 0, error: null })

const adjusting = ref(false)
const densityNote = ref('')
async function adjustDensity(widthDp: 0 | 384 | 400) {
  if (adjusting.value || !stats.value.connected) return
  adjusting.value = true
  try {
    // Use the guest display width, independent of video scaling and macOS zoom.
    const shell = async (command:string) => {
      const result = await apiRequest(hostIp, `/android_api/v2/${dbId}/system/shell`, { command }, { port })
      if (result.code !== 200 || result.data?.exit_code !== 0) throw Error()
      return String(result.data.stdout)
    }
    const dimensions = [...(await shell('wm size')).matchAll(/size:\s*(\d+)x(\d+)/gi)].at(-1)
    if (!dimensions) throw Error()
    const shortEdge = Math.min(Number(dimensions[1]),Number(dimensions[2]))
    const target = widthDp ? Math.round(shortEdge * 160 / widthDp) : 0
    if (widthDp && (!Number.isInteger(target) || target < 72 || target > 640)) throw Error()
    await shell('wm density ' + (target || 'reset'))
    const density = await shell('wm density')
    const actual = Number(density.match(/Override density:\s*(\d+)/i)?.[1] || 0)
    if (!/Physical density:/i.test(density) || actual !== target) throw Error()
    densityNote.value = target ? t('已调整到 {target} DPI', { target }) : t('已恢复云机默认显示密度')
  } catch {
    densityNote.value = t('无法确认显示密度，请检查云机连接和权限')
  } finally { adjusting.value = false }
}
function resizeWindow(preset: 'compact' | 'regular' | 'fit') {
  window.kilorayDesktop?.fitPhoneWindow?.({ ...video.value, drawer: drawerOpen.value, preset })
}
function fitWindow() {
  window.kilorayDesktop?.fitPhoneWindow?.({ ...video.value, drawer: drawerOpen.value })
}
watch([video, drawerOpen], fitWindow)
// Track zoom changes without making manual window drags trigger another resize.
let lastScale = window.devicePixelRatio
function checkZoom() {
  if (window.devicePixelRatio === lastScale) return
  lastScale = window.devicePixelRatio
  fitWindow()
}

let player: ScrcpyPlayer | null = null
const isDragging = ref(false)
let unsubSync: (() => void) | null = null
let unsubTargets: (() => void) | null = null

const tabs = [
  { id: 'input', label: '输入与剪贴板', icon: Clipboard },
  { id: 'files', label: '文件与应用', icon: Folder },
  { id: 'battery', label: '电池', icon: Battery },
  { id: 'sensor', label: '传感器', icon: Activity },
  { id: 'comm', label: 'SIM 与短信', icon: MessageSquare },
  { id: 'gps', label: '定位', icon: MapPin },
  { id: 'camera', label: '测试相机', icon: Video },
  { id: 'realism', label: '防检测与拟真', icon: ShieldCheck },
  { id: 'shell', label: 'Shell', icon: Terminal }
]
const previousTab = localStorage.getItem('phone.tool')
if (previousTab && tabs.some(tab => tab.id === previousTab)) activeTab.value = previousTab
watch(activeTab, id => localStorage.setItem('phone.tool', id))

const textInput = ref('')
const clipText = ref('')
const topAppInfo = ref('')
const fileDir = ref('/sdcard')
const files = ref<any[]>([])
const bat = reactive({ level: 85, temperature: 320, status: 2 })
const batInfo = ref<{ level: number; status: number; temperature: number; present: boolean } | null>(null)
const jitterEnabled = ref(false)
const jitterInfo = ref('')
const rootHideInfo = ref('')
const hidePkgInput = ref('')
const hiddenPkgs = ref<string[]>([])
const ipGeoInfo = ref<any | null>(null)
const sensors = ref<SensorInfo[]>([])
const sensorType = ref(1)
const sensorValues = ref<(number | string)[]>([])
const sensorBusy = ref(false)
const sensorOut = ref('')
const currentSensor = computed(() => sensors.value.find(s => s.type === sensorType.value))
const sensorOptions = computed(() => sensors.value.map(sensor => {
  const name = sensorName(sensor)
  // Preserve vendor labels on sensors outside the built-in definitions.
  const label = sensorFields(sensor.type).length ? name.split(' · ').map(part => t(part)).join(' · ') : name
  return { type: sensor.type, label }
}))
function sensorIssueLabel(issue: string) {
  const prefix = '超出量程，最大绝对值为 '
  return issue.startsWith(prefix)
    ? t('超出量程，最大绝对值为 {max}', { max: issue.slice(prefix.length) })
    : t(issue)
}
const fields = computed(() => sensorFields(sensorType.value))
const sensorIssue = computed(() => currentSensor.value ? sensorError(currentSensor.value, sensorValues.value) : t('未选择传感器'))
const simPhone = ref('')
const simInfo = ref('')
const simBusy = ref(false)
const simRestart = ref(false)
const validPhone = computed(() => /^\+?[0-9]{6,15}$/.test(simPhone.value))
watch([drawerOpen, activeTab], ([open, tab]) => {
  if (open && tab === 'sensor') void loadSensors()
  if (open && tab === 'comm') void readSim()
}, { immediate: true })
const contactName = ref('')
const contactPhone = ref('')
const smsFrom = ref('10086')
const smsBody = ref('验证码 654321')
const commKind = ref('')
const commStatus = ref('')
const commItems = ref<Array<{ title: string; sub: string }>>([])
const gps = reactive({ lat: 34.0522, lon: -118.2437 })
const gpsInfo = ref<any | null>(null)
const shellCmd = ref('getprop ro.product.model; getprop ro.build.version.release')
const shellOut = ref('')

let retryTimer: number | null = null
let streamAttempt = 0

const recording = ref(false)
const saving = ref(false)
const elapsed = ref(0)
const duration = computed(() => [Math.floor(elapsed.value / 60), elapsed.value % 60].map(n => String(n).padStart(2, '0')).join(':'))
let recordTimer = 0
let sampleBytes = 0
let samples: VideoSample[] = []
let lastFrameTime = 0
let recordSize = video.value
let currentKey: VideoSample | undefined

function beginRecording() {
  if (!stats.value.connected || saving.value || recording.value) return
  samples = []
  sampleBytes = elapsed.value = 0
  recordSize = video.value
  recording.value = true
  const started = performance.now()
  recordTimer = window.setInterval(() => { elapsed.value = Math.floor((performance.now() - started) / 1000) }, 500)
  if (currentKey) receiveSample(currentKey)
}

function receiveSample(frame: VideoSample) {
  currentKey = frame.key ? frame : undefined
  if (!recording.value || !frame.key && !samples.length) return
  lastFrameTime = performance.now()
  samples.push(frame)
  sampleBytes += frame.data.byteLength
  // Bound renderer memory (including Base64 IPC copies) on long recordings.
  if (sampleBytes >= 64 * 1024 * 1024 || samples.length >= 100000) void stopRecording()
}
async function stopRecording() {
  if (!recording.value) return
  recording.value = false
  clearInterval(recordTimer)
  const frames = samples
  samples = []
  const hold = (performance.now() - lastFrameTime) / 1000
  saving.value = true
  try {
    const { exportRecording } = await import('@/stream/recording')
    const data = await exportRecording(frames, recordSize.width, recordSize.height, hold)
    const filename = 'KILORAY-' + new Date().toISOString().slice(0, 19).replace(/:/g, '-') + '.mp4'
    if (!window.kilorayDesktop?.saveBuffer) throw new Error(t('当前窗口无法导出文件'))
    await window.kilorayDesktop.saveBuffer(filename, data)
  } catch (err: any) {
    store.notify(t('录制未保存，{message}', { message: err.message }), 'err')
  } finally { saving.value = false }
}
function beforeClose(event: BeforeUnloadEvent) {
  if (recording.value || saving.value) {
    event.preventDefault()
    event.returnValue = false
    void stopRecording()
  }
}

let sizing: ReturnType<typeof watchStreamSize> | undefined
watch([recording, saving, isDragging], () => {
  if (!recording.value && !saving.value && !isDragging.value) sizing?.schedule()
})

async function connectStream(attempt = 0) {
  sizing?.stop()
  sizing = undefined
  endPinch()
  currentKey = undefined
  void stopRecording()
  const token = ++streamAttempt
  connectionError.value = ''
  stats.value.error = null
  if (retryTimer !== null) { clearTimeout(retryTimer); retryTimer = null }
  if (isIos) {
    closeIosH264()
    stats.value.connected = false
    iosStreamSrc.value = ''
    statusText.value = t('正在连接 iOS H.264 视频流…')
    try {
      const listRes = await apiRequest(hostIp, '/ios_api/v1/list?probe=0', undefined, { port })
      if (token !== streamAttempt) return
      const vm = (listRes.data?.list || []).find((x: any) => x.id === dbId)
      const wsPort = Number(vm?.ws_port || (vm?.web_port ? Number(vm.web_port) + 1000 : 0))
      if (wsPort && typeof VideoDecoder !== 'undefined') {
        iosUseH264.value = true
        const url = streamUrl(hostIp, wsPort) + (isRemoteHost(hostIp) ? '' : '/') + '?id=' + encodeURIComponent(dbId)
        const ws = new WebSocket(url)
        ws.binaryType = 'arraybuffer'
        iosWs = ws
        ws.onclose = ws.onerror = () => iosFallback(token)
        iosFallbackTimer = window.setTimeout(() => iosFallback(token), 8000)
        const dec = new VideoDecoder({
          output: (frame) => {
            if (iosWs !== ws || token !== streamAttempt) { frame.close(); return }
            const canvas = iosCanvasEl.value
            const ctx = canvas?.getContext('2d')
            if (!canvas || !ctx) { frame.close(); iosFallback(token); return }
            try {
              if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) {
                canvas.width = frame.displayWidth
                canvas.height = frame.displayHeight
                if (video.value.width !== frame.displayWidth || video.value.height !== frame.displayHeight) {
                  void stopRecording()
                  video.value = { width: frame.displayWidth, height: frame.displayHeight }
                }
              }
              ctx.drawImage(frame, 0, 0)
            } catch { iosFallback(token); return }
            finally { frame.close() }
            window.clearTimeout(iosFallbackTimer)
            stats.value.error = null
            stats.value.connected = true
            stats.value.width = canvas.width
            stats.value.height = canvas.height
            stats.value.packets++
          },
          error: () => { if (iosWs === ws) iosFallback(token) }
        })
        iosDecoder = dec
        let iosConfigured = false
        let iosCodec = 'avc1.42C020'
        function extractAvcCodec(buf: Uint8Array): string {
          for (let i = 0; i <= buf.length - 8; i++) {
            if (buf[i] === 0 && buf[i + 1] === 0) {
              const len = buf[i + 2] === 1 ? 3 : (buf[i + 2] === 0 && buf[i + 3] === 1 ? 4 : 0)
              if (len && (buf[i + len] & 0x1f) === 7 && i + len + 3 < buf.length) {
                const hex = (n: number) => n.toString(16).padStart(2, '0').toUpperCase()
                return `avc1.${hex(buf[i + len + 1])}${hex(buf[i + len + 2])}${hex(buf[i + len + 3])}`
              }
            }
          }
          return 'avc1.42C020'
        }
        ws.onopen = () => {
          const savedFps = Number(localStorage.getItem('ios.stream.fps'))
          const savedBitrate = Number(localStorage.getItem('ios.stream.bitrate'))
          if (savedFps || savedBitrate) {
            ws.send(JSON.stringify({ t: 'quality', fps: savedFps || 24, bitrate: savedBitrate || 1048576 }))
          }
        }
        ws.onmessage = (ev) => {
          if (typeof ev.data === 'string') return
          const bytes = new Uint8Array(ev.data as ArrayBuffer)
          if (bytes.length < 6) return
          const isKey = bytes[0] === 1
          const payload = bytes.subarray(1)
          if (isKey && !iosConfigured) {
            iosCodec = extractAvcCodec(payload)
            try { dec.configure({ codec: iosCodec, optimizeForLatency: true, hardwareAcceleration: 'no-preference' }) }
            catch { iosFallback(token); return }
            iosConfigured = true
          }
          if (isKey) iosHasKey = true
          if (!iosHasKey || dec.state !== 'configured') return
          const ts = (iosTs += 41666)
          receiveSample({ data: payload.slice(), key: isKey, timestamp: ts, codec: iosCodec })
          try {
            dec.decode(new EncodedVideoChunk({
              type: isKey ? 'key' : 'delta',
              timestamp: ts,
              data: payload
            }))
          } catch { iosFallback(token) }
        }
        return
      }
    } catch { /* MJPEG remains available on hosts without an encoder. */ }
    iosFallback(token)
    return
  }
  statusText.value = attempt ? t('等待推流服务就绪 ({attempt}/10)…', { attempt }) : t('正在获取推流端口…')
  const det = await apiRequest(hostIp, `/container_api/v1/get_android_detail/${dbId}`, undefined, { port })
    .catch(() => null)
  if (token !== streamAttempt || !canvasEl.value) return
  if (!det) {
    connectionError.value = t('无法连接主机')
    return
  }
  if (det.code !== 200 || !det.data?.tcp_port) {
    if (attempt < 10) {
      retryTimer = window.setTimeout(() => connectStream(attempt + 1), Math.min(4500, 1200 + attempt * 550))
      return
    }
    connectionError.value = det.code === 200 ? t('投屏服务尚未就绪') : det.msg || t('无法获取投屏端口')
    return
  }
  if (!player) {
    let autoReconnects = 0
    player = new ScrcpyPlayer(canvasEl.value, s => {
      const justConnected = s.connected && !stats.value.connected
      stats.value = s
      if (justConnected) {
        autoReconnects = 0
        sizing?.schedule()
      }
      if (!s.connected) {
        currentKey = undefined
        void stopRecording()
        if (s.error && autoReconnects < 5 && retryTimer === null && !document.hidden) {
          autoReconnects += 1
          statusText.value = t('视频连接波动，正在自动重连 ({n}/5)…', { n: autoReconnects })
          retryTimer = window.setTimeout(() => {
            retryTimer = null
            void connectStream(0)
          }, Math.min(5000, 1200 * autoReconnects))
        }
      }
      if (s.connected && (s.width !== video.value.width || s.height !== video.value.height)) {
        endPinch()
        void stopRecording()
        video.value = { width: s.width, height: s.height }
      }
    })
    player.onEncodedFrame = receiveSample
    player.onConfigurationChange = () => { currentKey = undefined; void stopRecording() }
  }
  statusText.value = t('正在建立 WebCodecs 视频与音频流…')
  const ports = det.data
  const openAndroid = (size?: number) => {
    currentKey = undefined
    try {
      player?.connect(hostIp, ports.tcp_port, ports.tcp_control_port, ports.tcp_audio_port, false, size)
    } catch {
      player?.disconnect()
      connectionError.value = t('投屏通道不可用')
    }
  }
  adaptiveStream.value = ports.adaptive_stream === true
  if (adaptiveStream.value) {
    const source = Math.max(Number(ports.width), Number(ports.height)) || nativeLongEdge
    sizing = watchStreamSize(canvasEl.value, source, () => stats.value.connected && !stats.value.error &&
      retryTimer === null && !recording.value && !saving.value && !isDragging.value && !pinch.active, openAndroid)
  }
  openAndroid(sizing?.initial)
}

function sendPacket(packet: Uint8Array) {
  if (!player?.sendControl(packet)) return
  if (syncEnabled.value) {
    if (syncTargets.value.length) {
      window.kilorayDesktop?.broadcastControl(syncTargets.value, Array.from(packet))
    }
    if (groupHub && groupSummary.value.total > 0) {
      groupHub.broadcast(packet)
    }
  }
}

function toggleMute() {
  player?.setMuted(!stats.value.muted)
}

async function openScdModal() {
  scdOpen.value = true
  if (isIos) {
    scdForm.max_fps = Number(localStorage.getItem('ios.stream.fps')) || 30
    scdForm.video_bit_rate = Number(localStorage.getItem('ios.stream.bitrate')) || 2097152
    scdForm.audio = false
    return
  }
  const request = ++scdRequest
  scdBusy.value = true
  const res = await apiRequest(hostIp, `/container_api/v1/scd_config/${dbId}`, undefined, { port, timeoutMs: 10000 }).catch(() => null)
  if (request !== scdRequest) return
  scdBusy.value = false
  if (!scdOpen.value) return
  if (res?.code === 200 && res.data?.config) {
    const c = res.data.config
    scdForm.max_size = Number(c.max_size) || 4096
    if (c.max_fps) scdForm.max_fps = Number(c.max_fps)
    if (c.video_bit_rate) scdForm.video_bit_rate = Number(c.video_bit_rate)
    scdForm.audio = c.audio !== 'false'
  } else {
    scdOpen.value = false
    store.notify(t('未能读取投屏设置，请重试'), 'err')
  }
}

async function applyScd() {
  if (isIos) {
    localStorage.setItem('ios.stream.fps', String(scdForm.max_fps))
    localStorage.setItem('ios.stream.bitrate', String(scdForm.video_bit_rate))
    if (iosWs?.readyState === WebSocket.OPEN) {
      iosWs.send(JSON.stringify({ t: 'quality', fps: scdForm.max_fps, bitrate: scdForm.video_bit_rate }))
    }
    scdOpen.value = false
    store.notify(t('iOS 画质参数已应用'), 'ok')
    return
  }
  if (scdBusy.value) return
  const request = ++scdRequest
  scdBusy.value = true
  const res = await apiRequest(hostIp, `/container_api/v1/scd_config/${dbId}`, {
    scdArgs: JSON.stringify({
      ...(adaptiveStream.value ? { max_size: String(scdForm.max_size) } : {}),
      max_fps: String(scdForm.max_fps),
      video_bit_rate: String(scdForm.video_bit_rate),
      audio: scdForm.audio ? 'true' : 'false'
    })
  }, { port }).catch(() => null)
  if (res?.code !== 200) {
    if (request === scdRequest) scdBusy.value = false
    store.notify(res?.msg || t('未能保存投屏设置，请重试'), 'err')
    return
  }
  const restart = await apiRequest(hostIp, `/container_api/v1/scd_restart/${dbId}`, {}, { port }).catch(() => null)
  if (request === scdRequest) {
    scdBusy.value = false
    scdOpen.value = false
  }
  if (restart?.code !== 200) store.notify(t('设置已保存，未收到重启投屏的确认'), 'err')
  if (retryTimer !== null) clearTimeout(retryTimer)
  retryTimer = window.setTimeout(connectStream, 1800)
}

function coords(ev: MouseEvent | Touch) {
  const c = canvasEl.value!
  const rect = c.getBoundingClientRect()
  const { width, height } = player?.getDimensions() || { width: 480, height: 854 }
  return {
    x: ((ev.clientX - rect.left) / rect.width) * width,
    y: ((ev.clientY - rect.top) / rect.height) * height,
    width,
    height
  }
}

function onMouseDown(ev: MouseEvent) {
  if (!player || ev.button !== 0) return
  endPinch()
  canvasEl.value?.focus()
  isDragging.value = true
  const p = coords(ev)
  sendPacket(encodeTouchEvent(0, p.x, p.y, p.width, p.height))
}
function onMouseMove(ev: MouseEvent) {
  if (!player || !isDragging.value) return
  const p = coords(ev)
  sendPacket(encodeTouchEvent(2, p.x, p.y, p.width, p.height))
}
function onMouseUp(ev: MouseEvent) {
  if (!player || !isDragging.value) return
  isDragging.value = false
  const p = coords(ev)
  sendPacket(encodeTouchEvent(1, p.x, p.y, p.width, p.height))
}
const pinch = new Pinch(sendPacket)
function endPinch() {
  if (pinch.active) sizing?.schedule()
  pinch.end()
}
function onTouch(ev: TouchEvent) {
  if (ev.touches.length === 2 && stats.value.connected) {
    ev.preventDefault()
    pinch.touch([coords(ev.touches[0]), coords(ev.touches[1])])
  } else if (pinch.active) {
    ev.preventDefault()
    endPinch()
  }
}
function onWheel(ev: WheelEvent) {
  if (!player) return
  const p = coords(ev)
  if (ev.ctrlKey || ev.metaKey || wheelZoom.value) {
    if (!isDragging.value) pinch.scroll(p, ev.deltaY * (ev.deltaMode === 1 ? 20 : 1))
    return
  }
  sendPacket(encodeScrollEvent(p.x, p.y, p.width, p.height, -ev.deltaX / 120, -ev.deltaY / 120))
}
let transferring = false
async function syncClipboard(key: string) {
  if (transferring || !window.kilorayDesktop || !stats.value.connected) return
  transferring = true
  try {
    // Clipboard operations belong only to the focused device, including when
    // controls are mirrored to a group.
    const androidKey = (code: number) => {
      if (!player?.sendControl(encodeKeyEvent(0, code)) || !player.sendControl(encodeKeyEvent(1, code))) {
        throw Error(t('云机控制通道未连接'))
      }
    }
    if (key === 'c') {
      androidKey(278)
      await new Promise(resolve => setTimeout(resolve, 160))
      const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/clipboard/get`, undefined, { port })
      if (res.code !== 200) throw Error(res.msg)
      if (!res.data?.text) return
      await window.kilorayDesktop.writeLocalClipboard(res.data.text)
      clipText.value = res.data.text
    } else {
      const text = await window.kilorayDesktop.readLocalClipboard()
      if (!text) return
      const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/clipboard/set`, { text }, { port })
      if (res.code !== 200) throw Error(res.msg)
      clipText.value = text
      androidKey(279)
    }
  } catch (err: any) { store.notify(t('剪贴板同步失败，{message}', { message: err.message }), 'err') }
  finally { transferring = false }
}
async function onCanvasKeyDown(ev: KeyboardEvent) {
  if ((ev.metaKey || ev.ctrlKey) && ['c', 'v'].includes(ev.key.toLowerCase())) {
    ev.preventDefault()
    if (!ev.repeat) await syncClipboard(ev.key.toLowerCase())
    return
  }
  const keyMap: Record<string, number> = {
    Backspace: 67, Enter: 66, Tab: 61, Escape: 4, Delete: 112,
    ArrowUp: 19, ArrowDown: 20, ArrowLeft: 21, ArrowRight: 22
  }
  if (keyMap[ev.key] !== undefined) {
    ev.preventDefault()
    sendAndroidKey(keyMap[ev.key])
  } else if (ev.key.length === 1 && !ev.metaKey && !ev.ctrlKey && !ev.altKey) {
    ev.preventDefault()
    if (/^[\x20-\x7e]$/.test(ev.key) && stats.value.connected) {
      sendPacket(encodeTextEvent(ev.key))
    } else {
      apiRequest(hostIp, `/android_api/v2/${dbId}/input/text`, { text: ev.key }, { port })
    }
  }
}
async function onDropFiles(ev: DragEvent) {
  dragHover.value = false
  if (isIos) return
  const dropped = Array.from(ev.dataTransfer?.files || [])
  if (!dropped.length) return
  const { packages, others } = splitDroppedFiles(dropped)
  if (packages.length) await installLocalApk(packages)
  if (others.length) {
    store.notify(t('正在上传 {count} 个文件到 /sdcard/Download…', { count: others.length }), 'info')
    const form = new FormData()
    form.append('db_ids', dbId)
    for (const f of others) form.append('file', f, f.name)
    const res = await apiUploadFile(hostIp, '/android_api/v1/upload_file_android_upload', form, port)
    store.notify(res.code === 200 ? t('拖拽上传完成') : t('上传失败，{message}', { message: res.msg }), res.code === 200 ? 'ok' : 'err')
  }
}
const exportPackage = ref('')
const exporting = ref(false)
async function exportApk() {
  const name = exportPackage.value
  if (!name || exporting.value) return
  exporting.value = true
  try {
    const response = await fetch(`${baseUrl(hostIp, port)}/android_api/v1/export_phone_apk`, {
      method: 'POST', redirect: 'error', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ db_id: dbId, package_name: name }), signal: AbortSignal.timeout(300000)
    })
    const type = response.headers.get('content-type')?.split(';')[0]
    if (type === 'application/json') throw new Error((await response.json()).msg)
    if (!response.ok || !['application/zip', 'application/vnd.android.package-archive'].includes(type || '')) {
      throw new Error(t('未收到安装包'))
    }
    const link = document.createElement('a')
    link.download = name + (type === 'application/zip' ? '.apks' : '.apk')
    link.href = URL.createObjectURL(await response.blob())
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 60000)
    store.notify(t('已提交下载 {name}', { name: link.download }), 'info')
  } catch (error: any) {
    store.notify(t('导出失败，{message}', { message: error.message }), 'err')
  } finally { exporting.value = false }
}

async function downloadRemoteFile(name: string) {
  const full = fileDir.value.replace(/\/$/, '') + '/' + name
  try {
    const resp = await fetch(`${baseUrl(hostIp, port)}/android_api/v2/${dbId}/file/export?path=${encodeURIComponent(full)}`, { redirect: 'error' })
    if (!resp.ok) { store.notify(t('下载失败 · HTTP {status}', { status: resp.status }), 'err'); return }
    if (resp.headers.get('content-type')?.includes('application/json')) throw new Error((await resp.json()).msg)
    const buf = new Uint8Array(await resp.arrayBuffer())
    let bin = ''
    for (let i = 0; i < buf.length; i += 0x8000) {
      bin += String.fromCharCode(...buf.subarray(i, i + 0x8000))
    }
    const saved = await window.kilorayDesktop?.saveBuffer(name, btoa(bin))
    if (saved?.saved) store.notify(t('文件已下载至 {path}', { path: saved.path }), 'ok')
  } catch (e: any) {
    store.notify(t('下载失败，{message}', { message: e.message }), 'err')
  }
}
function sendIosKeyAction(code: number) {
  if (code === 3) void iosPost('api/swipe', { x0: 0.5, y0: 0.995, x1: 0.5, y1: 0.4, duration: 0.25 })
  else if (code === 187) void iosPost('api/swipe', { x0: 0.85, y0: 0.0, x1: 0.85, y1: 0.45, duration: 0.25 })
  else if (code === 26) void iosPost('api/key', { name: 'power' })
  else if (code === 24) void iosPost('api/key', { name: 'volup' })
  else if (code === 25) void iosPost('api/key', { name: 'voldown' })
}
function sendAndroidKey(code: number) {
  if (isIos) {
    sendIosKeyAction(code)
    if (syncEnabled.value && syncTargets.value.length) {
      window.kilorayDesktop?.broadcastControl(syncTargets.value, Array.from(encodeKeyEvent(0, code)))
      window.kilorayDesktop?.broadcastControl(syncTargets.value, Array.from(encodeKeyEvent(1, code)))
    }
    return
  }
  if (player && stats.value.connected) {
    sendPacket(encodeKeyEvent(0, code))
    sendPacket(encodeKeyEvent(1, code))
  } else {
    apiRequest(hostIp, `/android_api/v2/${dbId}/input/keyevent`, { key_code: code }, { port })
  }
}
function rotateScreen() {
  sendPacket(encodeRotateEvent())
}

async function togglePin() {
  pinned.value = !!(await window.kilorayDesktop?.setAlwaysOnTop(!pinned.value))
}
async function saveScreenshot() {
  if (isIos) {
    if (!stats.value.connected) return
    const image = iosImgEl.value
    const canvas = iosCanvasEl.value ?? document.createElement('canvas')
    if (image && image.naturalWidth) {
      canvas.width = image.naturalWidth
      canvas.height = image.naturalHeight
      canvas.getContext('2d')?.drawImage(image, 0, 0)
    }
    if (iosCanvasEl.value || image?.naturalWidth) {
      await window.kilorayDesktop?.saveBuffer(`${deviceName}-${Date.now()}.png`, canvas.toDataURL('image/png').split(',')[1])
    }
    return
  }
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/screenshot/data_url`, undefined, { port })
  if (res.code === 200 && typeof res.data === 'string') {
    const b64 = res.data.split(',')[1]
    const saved = await window.kilorayDesktop?.saveBuffer(`${deviceName}-${Date.now()}.png`, b64)
    if (saved?.saved) store.notify(t('截图已保存至 {path}', { path: saved.path }), 'ok')
  }
}

async function injectText() {
  if (!textInput.value) return
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/input/text`, { text: textInput.value }, { port })
  if (res.code === 200) { textInput.value = ''; store.notify(t('已发送文本'), 'ok') }
  else store.notify(res.msg, 'err')
}
async function readClip() {
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/clipboard/get`, undefined, { port })
  if (res.code === 200) clipText.value = res.data?.text || ''
}
async function writeClip() {
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/clipboard/set`, { text: clipText.value }, { port })
  store.notify(res.code === 200 ? t('已写入剪贴板') : res.msg, res.code === 200 ? 'ok' : 'err')
}
async function checkTopApp() {
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/activity/top_activity`, undefined, { port })
  if (res.code === 200 && res.data) {
    const pkg = res.data.package_name || t('未知')
    const cls = res.data.class_name || ''
    topAppInfo.value = cls ? `${pkg} (${cls.split('.').pop()})` : pkg
  } else {
    topAppInfo.value = res.msg || t('查询失败')
  }
}
async function stopFrontApp() {
  const res = await apiRequest(hostIp, `/android_api/v1/stop_front_app/${dbId}`, {}, { port })
  store.notify(res.code === 200 ? t('已停止前台应用') : res.msg, res.code === 200 ? 'ok' : 'err')
}

async function listFiles() {
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/file/list?path=${encodeURIComponent(fileDir.value)}`, undefined, { port })
  files.value = res.data?.files || []
}
async function uploadLocalFile() {
  const picked = await window.kilorayDesktop?.pickFile({ multi: true })
  if (!picked?.length) return
  const form = new FormData()
  form.append('db_ids', dbId)
  for (const p of picked) form.append('file', base64ToBlob(await window.kilorayDesktop!.readFileBase64(p.path)), p.name)
  const res = await apiUploadFile(hostIp, '/android_api/v1/upload_file_android_upload', form, port)
  store.notify(res.code === 200 ? t('文件上传成功') : res.msg, res.code === 200 ? 'ok' : 'err')
}
const packagePicker = ref<HTMLInputElement>()
const installing = ref(false)
const installError = ref('')
async function installLocalApk(packages: File[]) {
  if (!packages.length) return
  if (installing.value) return store.notify(t('正在安装应用，请稍后重试'), 'err')
  installing.value = true
  installError.value = ''
  try {
    store.notify(t('正在安装 {count} 个应用包…', { count: packages.length }), 'info')
    await installAndroidPackages(hostIp, port, [dbId], packages)
    store.notify(t('APK 安装成功'), 'ok')
  } catch (error) {
    installError.value = error instanceof Error ? error.message : t('安装失败')
    if (!drawerOpen.value || activeTab.value !== 'files') store.notify(installError.value, 'err')
  } finally {
    installing.value = false
  }
}

function batStatusLabel(st: number) {
  return t(({ 2: '充电中', 3: '放电中', 4: '未充电', 5: '已充满' } as Record<number, string>)[st] || '未知')
}
async function loadBattery() {
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/battery/get`, undefined, { port })
  if (res.code === 200 && res.data) {
    batInfo.value = {
      level: Number(res.data.level ?? 0),
      status: Number(res.data.status ?? 1),
      temperature: Number(res.data.temperature ?? 0),
      present: Boolean(res.data.present)
    }
    if (batInfo.value.level > 0) bat.level = batInfo.value.level
    if (batInfo.value.temperature > 0) bat.temperature = batInfo.value.temperature
    if ([2, 3, 5].includes(batInfo.value.status)) bat.status = batInfo.value.status
  } else {
    store.notify(res.msg || t('读取电池失败'), 'err')
  }
}
async function applyBattery() {
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/battery/set`, { level: bat.level, temperature: bat.temperature, status: bat.status }, { port })
  store.notify(res.code === 200 ? t('电池状态已更新') : res.msg, res.code === 200 ? 'ok' : 'err')
  await loadBattery()
}

async function phoneData(path: string, body?: object) {
  const res = await apiRequest(hostIp, path, body, { port })
  if (res.code !== 200) throw Error(res.msg || t('请求失败'))
  return res.data
}

async function loadSensors() {
  if (sensorBusy.value) return
  sensorBusy.value = true
  sensorOut.value = t('正在读取传感器…')
  sensors.value = []
  sensorValues.value = []
  try {
    const data = await phoneData(`/android_api/v2/${dbId}/sensor/list`)
    const list: SensorInfo[] = Array.isArray(data) ? data : data?.sensors || []
    sensors.value = list.filter((s, i) => list.findIndex(x => x.type === s.type) === i)
    if (!sensors.value.length) { sensorOut.value = t('当前云机未检测到传感器'); return }
    if (!currentSensor.value) sensorType.value = sensors.value[0].type
    await readSensor()
  } catch (error) { sensorOut.value = String(error) }
  finally { sensorBusy.value = false }
}

async function readSensor(expected?: number[]) {
  sensorBusy.value = true
  sensorValues.value = []
  sensorOut.value = t('正在读回…')
  try {
    const data = await phoneData(`/android_api/v2/${dbId}/sensor/get_data?type=${sensorType.value}`)
    if (!data?.available || !Array.isArray(data.values) || !data.values.length) throw Error(t('未收到传感器事件'))
    sensorValues.value = data.values.slice(0, fields.value.length)
    const status = !expected ? t('当前读数') : matchesReading(expected, data.values) ? t('已注入，读回一致') : t('读回与输入不一致')
    sensorOut.value = status + '\n' + data.values.join('，')
  } catch (error) { sensorOut.value = expected ? t('已提交，未能核对。{error}', { error: String(error) }) : String(error) }
  finally { sensorBusy.value = false }
}

async function injectSensor() {
  if (sensorIssue.value || sensorBusy.value) return
  const values = sensorValues.value.map(Number)
  sensorBusy.value = true
  sensorOut.value = t('正在注入…')
  try {
    await phoneData(`/android_api/v2/${dbId}/sensor/set_data`, { sensors: [{ type: sensorType.value, values }] })
    await readSensor(values)
  } catch (error) { sensorOut.value = String(error) }
  finally { sensorBusy.value = false }
}

async function readSim() {
  if (simBusy.value) return
  simBusy.value = true
  simInfo.value = t('正在读取 SIM…')
  try {
    const data = await phoneData(`/android_api/v2/${dbId}/sim/get`)
    simPhone.value = data.number || ''
    simInfo.value = data.sim_ready ? t('虚拟 SIM 已就绪，订阅 ID {id}', { id: data.subId }) : t('当前没有已就绪的虚拟 SIM')
  } catch (error) { simInfo.value = String(error) }
  finally { simBusy.value = false }
}

async function applySim() {
  if (simBusy.value || !validPhone.value) return
  simBusy.value = true
  try {
    await phoneData('/container_api/v1/update_sim_phone', { db_ids: [dbId], phone_number: simPhone.value, isRestart: simRestart.value })
    simInfo.value = simRestart.value ? t('已提交重启，开机后请读取 SIM 核对') : t('已保存，重启云机后生效')
    simRestart.value = false
  } catch (error) { simInfo.value = String(error) }
  finally { simBusy.value = false }
}
async function addContact() {
  const name = contactName.value.trim()
  const phone = contactPhone.value.trim()
  if (!name || !phone) { store.notify(t('请填写姓名和号码'), 'err'); return }
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/contact/add`, { name, phone }, { port })
  store.notify(res.code === 200 ? t('联系人已添加') : (res.msg || t('添加失败')), res.code === 200 ? 'ok' : 'err')
  if (res.code === 200) { contactName.value = ''; contactPhone.value = ''; await loadComm('contact/list') }
}
async function receiveSms() {
  const sender = smsFrom.value.trim()
  const body = smsBody.value.trim()
  if (!sender || !body) { store.notify(t('请填写发件人号码和短信内容'), 'err'); return }
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/sms/receive`, { sender, body }, { port })
  store.notify(res.code === 200 ? t('短信已注入收件箱') : (res.msg || t('注入失败')), res.code === 200 ? 'ok' : 'err')
  if (res.code === 200) await loadComm('sms/list')
}
async function loadJitterStatus() {
  const res = await apiRequest(hostIp, `/android_api/v1/sensor_jitter/${dbId}`, undefined, { port })
  if (res.code === 200 && res.data) {
    jitterEnabled.value = !!res.data.enabled
    jitterInfo.value = res.data.enabled ? t('运行中 · 间隔 {ms}ms · 已注入 {count} 次', { ms: res.data.interval_ms, count: res.data.ticks }) : t('未开启')
  } else {
    jitterInfo.value = res.msg || t('查询失败')
  }
}
async function toggleJitter(enabled: boolean) {
  const res = await apiRequest(hostIp, `/android_api/v1/sensor_jitter/${dbId}`, { enabled, interval_ms: 1500 }, { port })
  if (res.code === 200) {
    jitterEnabled.value = enabled
    jitterInfo.value = enabled ? t('已开启自然微抖动 (1500ms)') : t('已停止微抖动')
  } else {
    store.notify(res.msg || t('设置失败'), 'err')
  }
}
async function setRootHide(hideSu: boolean) {
  const res = await apiRequest(hostIp, '/android_api/v1/root_app', { db_ids: [dbId], hide_su: hideSu }, { port })
  if (res.code === 200) {
    rootHideInfo.value = hideSu ? t('已对普通 App 隐藏 /system/xbin/su (0750)') : t('已恢复默认权限 (0755)')
    store.notify(rootHideInfo.value, 'ok')
  } else {
    store.notify(res.msg || t('操作失败'), 'err')
  }
}
async function loadHiddenApps() {
  const res = await apiRequest(hostIp, `/android_api/v1/app_hide/${dbId}`, undefined, { port })
  if (res.code === 200) hiddenPkgs.value = res.data?.hidden_packages || []
  else store.notify(res.msg || t('读取失败'), 'err')
}
async function applyAppHide(hide: boolean) {
  const pkg = hidePkgInput.value.trim()
  if (!pkg) return
  const res = await apiRequest(hostIp, '/android_api/v1/app_hide', { db_ids: [dbId], packages: [pkg], hide }, { port })
  store.notify(res.code === 200 ? (hide ? t('已隐藏 {pkg}', { pkg }) : t('已恢复 {pkg}', { pkg })) : (res.msg || t('操作失败')), res.code === 200 ? 'ok' : 'err')
  if (res.code === 200) await loadHiddenApps()
}
async function checkIpGeo() {
  ipGeoInfo.value = { error: t('正在从云机内探测出口 IP…') }
  const res = await apiRequest(hostIp, `/android_api/v1/ip_geo/${dbId}`, undefined, { port, timeoutMs: 20000 })
  ipGeoInfo.value = res.code === 200 && res.data ? res.data : { error: res.msg || t('探测失败') }
}
async function loadComm(op: string) {
  commKind.value = op
  const titles: Record<string, string> = { 'contact/list': t('联系人'), 'sms/list': t('短信记录'), 'calllog/list': t('通话记录') }
  commStatus.value = titles[op] || t('记录')
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/${op}`, undefined, { port })
  if (res.code !== 200) {
    commItems.value = []
    store.notify(res.msg || t('读取失败'), 'err')
    return
  }
  const rows: any[] = Array.isArray(res.data) ? res.data : (res.data?.list || [])
  commItems.value = rows.slice(0, 30).map((r) => {
    if (op === 'contact/list') {
      const phones = Array.isArray(r.phones) ? r.phones.join(' / ') : (r.phone || '')
      return { title: r.display_name || r.name || t('未命名'), sub: phones || t('无号码') }
    }
    if (op === 'sms/list') {
      return { title: `${r.address || r.sender || t('未知号码')}`, sub: r.body || '' }
    }
    return { title: r.number || t('未知号码'), sub: t('时长 {duration} 秒', { duration: r.duration || 0 }) }
  })
}

function setGpsPreset(lat: number, lon: number) {
  gps.lat = lat
  gps.lon = lon
}
async function applyGps() {
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/location/set_data`, { latitude: gps.lat, longitude: gps.lon }, { port })
  if (res.code === 200) gpsInfo.value = res.data
  store.notify(res.code === 200 ? t('定位已生效') : (res.msg || t('定位注入失败')), res.code === 200 ? 'ok' : 'err')
}
async function readGps() {
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/location/get_data`, undefined, { port })
  if (res.code === 200) gpsInfo.value = res.data
  else store.notify(res.msg || t('读取定位失败'), 'err')
}

async function execShell() {
  const res = await apiRequest(hostIp, `/android_api/v2/${dbId}/system/shell`, { command: shellCmd.value }, { port })
  shellOut.value = res.code === 200 ? (res.data?.stdout || t('（空）')) : res.msg
}

onMounted(() => {
  fitWindow()
  window.addEventListener('resize', checkZoom)
  window.addEventListener('blur', endPinch)
  window.addEventListener('beforeunload', beforeClose)
  connectStream()
  if (window.kilorayDesktop?.onSyncControl && window.kilorayDesktop.onSetSyncTargets) {
    unsubSync = window.kilorayDesktop.onSyncControl((pkt) => {
      if (!stats.value.connected) return
      const bytes = new Uint8Array(pkt)
      if (isIos) {
        const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
        if (bytes[0] === 2 && bytes.length === 32) {
          const action = bytes[1]
          const w = view.getUint16(18, false) || 1
          const h = view.getUint16(20, false) || 1
          const x = Math.min(1, Math.max(0, view.getInt32(10, false) / w))
          const y = Math.min(1, Math.max(0, view.getInt32(14, false) / h))
          const phase = action === 0 ? 0 : action === 1 ? 2 : 1
          void iosPost('api/touch', { phase, x, y })
        } else if (bytes[0] === 0 && bytes.length === 14 && bytes[1] === 0) {
          sendIosKeyAction(view.getUint32(2, false))
        }
        return
      }
      if (!player) return
      const { width, height } = player.getDimensions()
      const packet = projectControl(bytes, width, height)
      if (packet) player.sendControl(packet)
    })
    unsubTargets = window.kilorayDesktop.onSetSyncTargets((targets) => {
      syncTargets.value = targets
      syncEnabled.value = targets.length > 0 || groupSummary.value.total > 0
    })
  }
  if (window.kilorayDesktop?.onSetSyncFollowers) {
    unsubFollowers = window.kilorayDesktop.onSetSyncFollowers((followers) => {
      if (!groupHub) {
        groupHub = new GroupControlHub((summary) => { groupSummary.value = summary })
      }
      groupHub.setFollowers(followers || [])
      if ((followers || []).length > 0) syncEnabled.value = true
    })
  }
})
onBeforeUnmount(() => {
  streamAttempt++
  closeIosH264()
  iosStreamSrc.value = ''
  iosQueue.length = 0
  clearInterval(recordTimer)
  endPinch()
  sizing?.stop()
  sizing = undefined
  window.removeEventListener('resize', checkZoom)
  window.removeEventListener('blur', endPinch)
  window.removeEventListener('beforeunload', beforeClose)
  if (retryTimer !== null) { clearTimeout(retryTimer); retryTimer = null }
  player?.disconnect()
  groupHub?.dispose()
  groupHub = null
  unsubSync?.()
  unsubTargets?.()
  unsubFollowers?.()
})
</script>

<style scoped>
/* The two 46px rows and 8px gutters are reserved by electron/phone-layout.cjs. */
.phone-shell {
  display:flex; flex-direction:column; height:100dvh;
  background:var(--wall); box-shadow:inset 0 1px var(--rim);
}
.phone-bar {
  flex:none; height:46px; min-width:0; user-select:none;
  display:flex; align-items:center; gap:8px; padding:0 8px 0 78px;
}
.bar-left { display:flex; flex:1; min-width:0; font-size:.98rem; font-weight:600; letter-spacing:-.015em; }
.name-start { white-space:nowrap; text-overflow:ellipsis; overflow:hidden; }
.name-end { flex:none; white-space:pre; }
.bar-right, .nav-group, .drawer-tabs { display:flex; align-items:center; }
.bar-right { flex:none; gap:1px; }
.phone-bar .bar-right .recording[aria-pressed=true] { color:var(--danger); }
.recording-time { position:absolute; top:8px; left:50%; transform:translateX(-50%); background:#161619c9; color:white; border-radius:20px; display:flex; align-items:center; gap:6px; font-variant-numeric:tabular-nums; padding:4px 9px; font-size:.85rem; pointer-events:none; }
.recording-time i { width:7px; height:7px; background:#ff453a; border-radius:50%; }
.wheel-mode { display:flex; background:var(--well); border-radius:13px; padding:3px; }
.wheel-mode button { flex:1; border:none; box-shadow:none; background:transparent; }
.wheel-mode button[aria-pressed=true] { background:var(--raised); box-shadow:var(--lift); }
:is(.bar-right, .nav-group, .drawer-tabs) button {
  padding:0; min-width:0; min-height:0; width:30px; height:30px;
  color:var(--fg); background:transparent; border:0; border-radius:10px; box-shadow:none;
}
:is(.bar-right, .nav-group, .drawer-tabs) button:hover:not(:disabled) {
  background:var(--well); box-shadow:inset 0 0 0 .5px var(--border);
}
:is(.bar-right, .drawer-tabs) button:is([aria-pressed=true],[aria-expanded=true]):not(:disabled) {
  background:var(--raised); box-shadow:var(--lift); color:var(--fg);
}
:is(.bar-right, .nav-group, .drawer-tabs) button:focus-visible { outline-offset:0; }
.phone-body { position:relative; flex:1; display:flex; min-height:0; }
.stage {
  flex:1; min-width:0; display:flex; flex-direction:column; padding:0 8px;
  container-type:inline-size;
}
.canvas-frame {
  position:relative; flex:1; min-height:0; container-type:size;
  display:grid; place-items:center; grid-template-columns:minmax(0,1fr); grid-template-rows:minmax(0,1fr);
}
.video-canvas {
  /* Size the element itself to the decoded picture. No letterbox inside the
     element, so pointer coordinates stay relative to the exact video edges. */
  width:min(100cqw, calc(100cqh * var(--video-ratio))); height:auto;
  aspect-ratio:var(--video-ratio); min-height:0; max-height:100%;
  background:#08080a; border-radius:12px; cursor:default; touch-action:none;
  box-shadow:0 0 0 1px #121215, 0 0 0 2px #909093, 0 1px 0 2px var(--rim), 0 5px 16px #0002;
}
.video-canvas:focus-visible, .video-canvas.drop-active { outline:2px solid var(--fg); outline-offset:3px; }
.video-canvas.dragging { cursor:grabbing; }
.stage-overlay {
  position:absolute; inset:50% auto auto 50%; transform:translate(-50%,-50%);
  display:flex; align-items:center; gap:10px; max-width:90%; width:max-content;
  padding:12px; border-radius:16px; background:var(--card); box-shadow:var(--lift);
  overflow-wrap:anywhere;
}
@media (prefers-reduced-motion:no-preference) {
  .loading { animation:progress 1s linear infinite; }
  @keyframes progress { to { transform:rotate(360deg); } }
}
.nav-strip { flex:none; display:flex; align-items:center; height:46px; gap:7px; justify-content:center; }
.nav-group {
  flex:none; gap:2px; padding:2px;
  background:linear-gradient(var(--rim),transparent),var(--well);
  box-shadow:inset 0 0 0 .5px var(--border), inset 0 1px var(--rim); border-radius:22px;
}
.nav-group button { width:35px; border-radius:18px; }
@container (max-width:330px) {
  .nav-group button { width:30px; }
  .nav-group { gap:0; }
  .nav-strip { gap:5px; }
}
@container (max-width:274px) {
  .nav-group button { width:calc((100cqw - 20px) / 8); }
  .nav-strip { gap:4px; }
}
.drawer {
  flex:none; width:320px; min-height:0; display:flex; flex-direction:column;
  border-left:1px solid var(--border); background:var(--sidebar-material); border-radius:15px 0 0;
}
.drawer-tabs {
  flex:none; padding:3px; margin:8px 12px 4px;
  border-radius:13px; background:var(--well); box-shadow:inset 0 1px 1px #0001;
}
.drawer-tabs button { flex:1; }
.drawer-body { flex:1; min-height:0; overflow:auto; padding:13px 16px; display:flex; flex-direction:column; gap:15px; }
.drawer-body h2 { font-size:1.15rem; font-weight:630; letter-spacing:-.025em; margin:0; }
.sensor-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:8px; }
.sensor-grid.single { grid-template-columns:1fr; }
.sensor-grid input, .drawer-body select { min-width:0; width:100%; }
.drawer-body input[type="checkbox"] { width:auto; flex:none; }
.drawer-body .row { gap:7px; }
.install-error { color:var(--danger); overflow-wrap:anywhere; user-select:text; }
.drawer-body div.row { flex-wrap:wrap; }
.drawer-body .row > button { flex:none; max-width:100%; overflow-wrap:anywhere; }
.drawer-body .row > input:not([type="checkbox"]) { min-width:64px; }
.drawer-body :is(h2, small, .kv-row, .mono) { overflow-wrap:anywhere; }
.drawer-body .row > .field { flex:1; }
.drawer-body > * { flex-shrink:0; }
.file-list { max-height:360px; overflow:auto; display:flex; flex-direction:column; gap:4px; }
.file-row { display:flex; align-items:center; justify-content:space-between; font-size:.85rem; padding:5px 8px; border-radius:8px; background:var(--card); }
.ellipsis { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.out-box { background:var(--card); border-radius:10px; padding:10px; font-size:.85rem; max-height:220px; overflow:auto; white-space:pre-wrap; overflow-wrap:anywhere; margin:0; }
.kv-card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:10px 12px; display:flex; flex-direction:column; gap:6px; font-size:.86rem; }
.kv-row { display:flex; justify-content:space-between; align-items:center; gap:8px; }
.kv-row span { color:var(--muted); }
.comm-row { border-top:1px solid var(--border); padding-top:6px; display:flex; flex-direction:column; gap:2px; }
.comm-title { font-weight:600; font-size:.86rem; }
.comm-sub { color:var(--muted); font-size:.8rem; word-break:break-all; }
.stream-stats { display:grid; gap:5px; font-variant-numeric:tabular-nums; color:var(--muted); }
.frame-time { display:flex; flex-wrap:wrap; gap:2px 10px; font-size:.88rem; }
.frame-time span { white-space:nowrap; }
.frame-time span:first-child { white-space:normal; }
.modal-body .row { flex-wrap:wrap; }
.modal-body .row > .field { flex:1 1 160px; }
.modal-foot { flex-wrap:wrap; }
@media (max-width:359px) {
  .bar-right button { width:26px; }
  .bar-left { font-size:.89rem; }
  .phone-bar { gap:4px; padding-right:4px; }
  .name-end { max-width:75%; overflow:hidden; }
}
@media (width < 592px) {
  .drawer { position:absolute; inset:0 0 0 auto; width:min(320px,100%); box-shadow:var(--shadow); background:var(--bg-elev); }
}
</style>
