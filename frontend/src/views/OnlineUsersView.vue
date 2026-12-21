<template>
  <div class="panel panel-pad online-users" style="height: 100%; overflow-y: auto">
    <div class="detail-head">
      <div>
        <div class="panel-title" style="margin-bottom: 4px">在线用户</div>
        <div class="muted">
          查看当前活跃登录会话（同一账号多端登录会出现多行）；强制下线后该会话登录凭证立即失效
        </div>
      </div>
      <div class="ou-actions">
        <el-select v-model="windowMinutes" style="width: 150px" @change="load">
          <el-option :value="5" label="最近 5 分钟" />
          <el-option :value="15" label="最近 15 分钟" />
          <el-option :value="30" label="最近 30 分钟" />
          <el-option :value="60" label="最近 60 分钟" />
          <el-option :value="120" label="最近 120 分钟" />
        </el-select>
        <el-switch v-model="autoRefresh" active-text="自动刷新" />
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>

    <div class="ou-summary">
      <el-tag effect="plain" round>在线会话 {{ total }}</el-tag>
      <el-tag effect="plain" round type="success">在线用户 {{ uniqueUsers }}</el-tag>
      <el-tag effect="plain" round type="info">窗口 {{ activeWithinMinutes }} 分钟</el-tag>
      <span class="muted" style="font-size: 12px">生成时间：{{ generatedAt || '—' }}</span>
    </div>

    <el-alert
      v-if="degraded"
      type="warning"
      :closable="false"
      show-icon
      style="margin-bottom: 12px"
      title="数据库暂不可用：当前展示的是登录令牌快照，账号角色/状态可能不是最新，请稍后刷新重试。"
    />
    <el-alert
      type="info"
      :closable="false"
      show-icon
      style="margin-bottom: 12px"
      title="在线按最近活跃时间统计：关闭浏览器未点退出时，令牌到期或超过活跃窗口后会自动从列表消失。"
    />

    <el-table v-loading="loading" :data="rows" style="width: 100%" empty-text="当前没有在线用户">
      <el-table-column label="用户" min-width="180">
        <template #default="{ row }">
          <span class="ou-username">{{ row.username }}</span>
          <el-tag v-if="row.user_id === auth.user?.id" size="small" type="info" effect="plain">
            当前账号
          </el-tag>
          <div class="muted ou-sub">{{ row.nickname || '未设置昵称' }} · #{{ row.user_id }}</div>
        </template>
      </el-table-column>
      <el-table-column label="角色" width="120">
        <template #default="{ row }">
          <el-tag size="small" :type="roleTagType(row.role)" effect="plain">
            {{ roleLabel(row.role) }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="业务域" min-width="170">
        <template #default="{ row }">
          <template v-if="row.role === 'staff'">
            <el-tag
              v-for="scope in scopesOfRow(row)"
              :key="scope"
              size="small"
              effect="plain"
              type="warning"
              class="ou-scope-tag"
            >
              {{ scopeLabel(scope) }}
            </el-tag>
            <span v-if="!scopesOfRow(row).length" class="muted">未分配</span>
          </template>
          <span v-else class="muted">—</span>
        </template>
      </el-table-column>
      <el-table-column label="会话 ID" width="160">
        <template #default="{ row }">
          <code class="ou-session">{{ row.session_id }}</code>
        </template>
      </el-table-column>
      <el-table-column label="登录时间" width="160">
        <template #default="{ row }">{{ row.login_at || '—' }}</template>
      </el-table-column>
      <el-table-column label="最近活跃" min-width="160">
        <template #default="{ row }">
          <div>{{ row.last_seen_at || '—' }}</div>
          <div class="muted ou-sub">{{ idleLabel(row.idle_seconds) }}</div>
        </template>
      </el-table-column>
      <el-table-column label="凭证到期" width="160">
        <template #default="{ row }">{{ row.expires_at || '—' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="110" fixed="right">
        <template #default="{ row }">
          <el-button link type="danger" size="small" @click="kickUser(row)">强制下线</el-button>
        </template>
      </el-table-column>
    </el-table>

    <!-- 通用确认组件：强制下线必须经用户确认（确认请求由 Agent 动作层生成） -->
    <ConfirmActionDialog
      v-model="confirmVisible"
      :request="confirmRequest"
      :loading="confirmLoading"
      confirm-text="确认强制下线"
      cancel-text="取消"
      @confirm="confirm"
      @cancel="cancel"
    />
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import ConfirmActionDialog from '../components/ConfirmActionDialog.vue'
import { fetchOnlineUsers } from '../api/client'
import { useConfirmation } from '../composables/useConfirmation'
import { useAuthStore } from '../stores/auth'
import { scopeLabel, userScopes } from '../utils/permissions'
import type { OnlineUserItem } from '../types'

const auth = useAuthStore()

const rows = ref<OnlineUserItem[]>([])
const total = ref(0)
const uniqueUsers = ref(0)
const activeWithinMinutes = ref(30)
const generatedAt = ref<string | null>(null)
const degraded = ref(false)
const loading = ref(false)
const windowMinutes = ref(30)
const autoRefresh = ref(false)
let refreshTimer: ReturnType<typeof setInterval> | null = null
let requestSeq = 0

const {
  visible: confirmVisible,
  loading: confirmLoading,
  request: confirmRequest,
  run,
  confirm,
  cancel,
} = useConfirmation({
  onExecuted: async (payload) => {
    const result = payload.result || {}
    ElMessage.success(`已强制下线 ${result.username || `#${result.user_id ?? ''}`}`)
    await load()
  },
  onError: (message) => ElMessage.error(message),
})

const ROLE_LABELS: Record<string, string> = {
  admin: '管理员',
  staff: '业务处理人',
  student: '学生',
}

function roleLabel(role: string): string {
  return ROLE_LABELS[role] || role
}

function roleTagType(role: string): 'danger' | 'warning' | 'info' {
  if (role === 'admin') return 'danger'
  if (role === 'staff') return 'warning'
  return 'info'
}

function scopesOfRow(row: OnlineUserItem): string[] {
  return userScopes({ role: row.role, staff_scope: row.staff_scope })
}

function idleLabel(seconds: number): string {
  if (seconds < 60) return `${seconds} 秒前活跃`
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前活跃`
  return `${Math.floor(seconds / 3600)} 小时前活跃`
}

async function load() {
  const seq = ++requestSeq
  loading.value = true
  try {
    const data = await fetchOnlineUsers(windowMinutes.value)
    if (seq !== requestSeq) return
    rows.value = data.items
    total.value = data.total
    uniqueUsers.value = data.unique_users
    activeWithinMinutes.value = data.active_within_minutes
    generatedAt.value = data.generated_at
    degraded.value = Boolean(data.degraded)
  } catch (error: any) {
    if (seq !== requestSeq) return
    ElMessage.error(`加载在线用户失败：${error?.message || error}`)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

async function kickUser(row: OnlineUserItem) {
  await run('online_users.kick', { session_id: row.session_id })
}

function syncAutoRefresh(enabled: boolean) {
  if (refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
  }
  if (enabled) {
    refreshTimer = setInterval(() => {
      load()
    }, 10_000)
  }
}

watch(autoRefresh, syncAutoRefresh)

onMounted(load)
onBeforeUnmount(() => {
  if (refreshTimer) clearInterval(refreshTimer)
})
</script>

<style scoped>
.ou-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.ou-summary {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}

.ou-username {
  margin-right: 8px;
  font-weight: 500;
  color: var(--ink);
}

.ou-sub {
  font-size: 12px;
  margin-top: 2px;
}

.ou-session {
  font-size: 12px;
  padding: 1px 6px;
  border-radius: 6px;
  background: var(--paper);
  border: 1px solid var(--border);
}

.ou-scope-tag {
  margin: 2px 4px 2px 0;
}
</style>
