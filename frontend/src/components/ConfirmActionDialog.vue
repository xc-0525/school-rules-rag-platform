<template>
  <el-dialog
    :model-value="modelValue"
    :title="request?.title || '请确认操作'"
    width="480px"
    :close-on-click-modal="false"
    :close-on-press-escape="!loading"
    :show-close="!loading"
    @update:model-value="onVisibleChange"
  >
    <div v-if="request" class="confirm-body">
      <div class="confirm-summary">{{ request.summary }}</div>
      <div class="confirm-meta">
        <span class="muted">动作</span>
        <code>{{ request.action }}</code>
        <span class="muted">状态</span>
        <el-tag size="small" type="warning" effect="plain">待确认</el-tag>
      </div>
      <div v-if="paramEntries.length" class="confirm-params">
        <div v-for="[key, value] in paramEntries" :key="key" class="confirm-param">
          <span class="muted">{{ key }}</span>
          <span class="confirm-value">{{ displayValue(key, value) }}</span>
        </div>
      </div>
      <div class="muted confirm-tip">
        该操作由 Agent 发起，必须经你确认后才会执行；确认后不可撤销。如非本人本意，请点击取消。
      </div>
      <div v-if="request.expires_at" class="muted confirm-expire">
        确认请求有效期至：{{ request.expires_at }}
      </div>
    </div>
    <template #footer>
      <el-button :disabled="loading" @click="onCancel">{{ cancelText }}</el-button>
      <el-button type="primary" :loading="loading" @click="onConfirm">{{ confirmText }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { AgentConfirmation } from '../types'

/**
 * 原子确认组件：只负责展示待确认请求并回传「确认 / 取消」意图，
 * 不含任何业务逻辑，可被任意功能模块直接复用。
 */
const props = withDefaults(
  defineProps<{
    modelValue: boolean
    request: AgentConfirmation | null
    loading?: boolean
    confirmText?: string
    cancelText?: string
  }>(),
  {
    loading: false,
    confirmText: '确认执行',
    cancelText: '取消',
  },
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'confirm'): void
  (e: 'cancel'): void
}>()

const paramEntries = computed<Array<[string, any]>>(() =>
  Object.entries(props.request?.params || {}),
)

const SENSITIVE_KEY = /(password|passwd|token|secret|credential)/i

function displayValue(key: string, value: any): string {
  // 敏感参数一律脱敏，避免确认弹窗泄露密码等内容
  if (SENSITIVE_KEY.test(key)) return '••••••'
  if (value === null || value === undefined) return '—'
  if (typeof value === 'object') {
    const text = JSON.stringify(value)
    return text.length > 160 ? `${text.slice(0, 160)}…` : text
  }
  const text = String(value)
  return text.length > 160 ? `${text.slice(0, 160)}…` : text
}

function onVisibleChange(value: boolean) {
  if (!value && !props.loading) {
    // 关闭按钮/ESC：同时同步 v-model 与通知父组件取消，避免复用方只绑 v-model 时关不掉
    emit('update:modelValue', false)
    emit('cancel')
    return
  }
  emit('update:modelValue', value)
}

function onConfirm() {
  if (!props.loading) emit('confirm')
}

function onCancel() {
  if (!props.loading) emit('cancel')
}
</script>

<style scoped>
.confirm-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.confirm-summary {
  font-size: 15px;
  line-height: 1.7;
  color: var(--ink);
  font-weight: 500;
}

.confirm-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
}

.confirm-meta code {
  padding: 1px 6px;
  border-radius: 6px;
  background: var(--paper);
  border: 1px solid var(--border);
  font-size: 12px;
}

.confirm-params {
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--paper);
  padding: 8px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 200px;
  overflow: auto;
}

.confirm-param {
  display: grid;
  grid-template-columns: 110px 1fr;
  gap: 10px;
  font-size: 12px;
  line-height: 1.6;
}

.confirm-value {
  word-break: break-all;
  color: var(--ink);
}

.confirm-tip {
  font-size: 12px;
  line-height: 1.7;
}

.confirm-expire {
  font-size: 12px;
}
</style>
