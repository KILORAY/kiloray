<template>
  <div class="modal-backdrop" v-dialog="close" @click.self="close">
    <section class="modal" style="width:min(420px,94vw)" :aria-busy="busy">
      <div class="modal-head">{{ $t('从客户端移除主机？') }}</div>
      <div class="modal-body">
        <strong style="overflow-wrap:anywhere">{{ hostLabel(host) }}</strong>
        <p>{{ $t('只移除此电脑保存的连接。服务器和云机会继续运行，数据不会删除。') }}</p>
        <p v-if="isRemoteHost(host.ip)">{{ $t('本机保存的配对凭据也会删除，再次连接需要配对码。') }}</p>
        <p v-if="error" role="alert">{{ $t(error) }}</p>
      </div>
      <div class="modal-foot">
        <button :disabled="busy" @click="close">{{ $t('取消') }}</button>
        <button class="danger" :disabled="busy" @click="remove">{{ busy ? $t('正在移除…') : $t('确认移除') }}</button>
      </div>
    </section>
  </div>
</template>
<script setup lang="ts">
import { ref } from 'vue'
import { hostLabel, isRemoteHost } from '@/hostIdentity'
import { useAppStore } from '@/stores/appStore'
import type { HostRecord } from '@/types'
const props = defineProps<{ host: HostRecord }>()
const emit = defineEmits<{ close: [] }>()
const store = useAppStore()
const busy = ref(false)
const error = ref('')
function close() { if (!busy.value) emit('close') }
async function remove() {
  if (busy.value) return
  busy.value = true
  try {
    await store.removeHost(props.host.id)
    emit('close')
  } catch {
    error.value = '移除失败，请检查本机存储权限后重试。'
  } finally { busy.value = false }
}
</script>
