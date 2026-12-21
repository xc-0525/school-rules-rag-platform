<template>
  <router-view v-if="isLoginPage" />

  <el-container v-else class="app-shell">
    <el-aside width="236px" class="app-aside">
      <div class="brand">
        <img class="brand-emblem" :src="emblem" alt="武昌理工学院校徽" />
        <div class="brand-school">武昌理工学院</div>
        <div class="brand-en">WUCHANG UNIVERSITY OF TECHNOLOGY</div>
        <div class="brand-rule"></div>
        <div class="brand-title">校园服务智能问答</div>
        <div class="brand-sub">RAG · 多智能体协作</div>
      </div>

      <el-menu :default-active="activeMenu" router class="app-menu">
        <!-- 业务处理人：只显示自己业务域对应的页面 -->
        <template v-if="auth.isStaff">
          <li class="menu-group">业务处理</li>
          <el-menu-item v-if="auth.hasScope('repair')" index="/services?tab=repairs">
            <el-icon><Tools /></el-icon>
            <span>寝室报修</span>
          </el-menu-item>
          <el-menu-item v-if="auth.hasScope('ticket')" index="/admin/tickets">
            <el-icon><Tickets /></el-icon>
            <span>工单处理</span>
          </el-menu-item>
          <el-menu-item v-if="auth.hasScope('reservation')" index="/services?tab=reservations">
            <el-icon><Calendar /></el-icon>
            <span>图书馆预约</span>
          </el-menu-item>
          <el-menu-item v-if="auth.hasScope('lostfound')" index="/services?tab=lostfound">
            <el-icon><Search /></el-icon>
            <span>失物招领审核</span>
          </el-menu-item>
          <el-menu-item v-if="auth.hasScope('notice')" index="/notices">
            <el-icon><Bell /></el-icon>
            <span>校园公告</span>
          </el-menu-item>
          <el-menu-item v-if="auth.hasScope('knowledge')" index="/documents">
            <el-icon><Document /></el-icon>
            <span>知识库文档</span>
          </el-menu-item>
        </template>

        <template v-else>
          <li class="menu-group">智能问答</li>
          <el-menu-item index="/chat">
            <el-icon><ChatDotRound /></el-icon>
            <span>智能问答</span>
          </el-menu-item>
          <el-menu-item index="/history">
            <el-icon><Clock /></el-icon>
            <span>会话历史</span>
          </el-menu-item>

          <li class="menu-group">校园服务</li>
          <el-menu-item index="/notices">
            <el-icon><Bell /></el-icon>
            <span>校园公告</span>
          </el-menu-item>
          <el-menu-item index="/services">
            <el-icon><Suitcase /></el-icon>
            <span>校园服务</span>
          </el-menu-item>

          <li class="menu-group">系统</li>
          <el-menu-item v-if="auth.isAdmin" index="/admin/dashboard">
            <el-icon><DataAnalysis /></el-icon>
            <span>运营看板</span>
          </el-menu-item>
          <el-menu-item v-if="auth.hasScope('ticket')" index="/admin/tickets">
            <el-icon><Tickets /></el-icon>
            <span>工单处理</span>
          </el-menu-item>
          <el-menu-item v-if="auth.isAdmin" index="/admin/feedback">
            <el-icon><ChatLineSquare /></el-icon>
            <span>反馈工作台</span>
          </el-menu-item>
          <el-menu-item v-if="auth.isAdmin" index="/admin/online-users">
            <el-icon><Monitor /></el-icon>
            <span>在线用户</span>
          </el-menu-item>
          <el-menu-item v-if="auth.isAdmin" index="/admin/users">
            <el-icon><UserFilled /></el-icon>
            <span>用户管理</span>
          </el-menu-item>
          <el-menu-item index="/documents">
            <el-icon><Document /></el-icon>
            <span>文档管理</span>
          </el-menu-item>
          <el-menu-item index="/about">
            <el-icon><InfoFilled /></el-icon>
            <span>关于与状态</span>
          </el-menu-item>
        </template>
      </el-menu>

      <div class="aside-footer">
        <div class="status-grid">
          <div class="status-cell">
            <span>向量库</span>
            <b>{{ health?.modes?.vector || '-' }}</b>
          </div>
          <div class="status-cell">
            <span>知识图谱</span>
            <b>{{ health?.modes?.graph || '-' }}</b>
          </div>
        </div>
        <div v-if="health && !health.vector_ready" class="mode-warn">向量未预热完成</div>
        <div class="aside-motto">追求卓越 · 走向成功</div>
      </div>
    </el-aside>

    <el-container>
      <el-header class="app-header">
        <div class="page-title">{{ route.meta.title || '校园服务智能问答' }}</div>
        <div class="header-right">
          <span class="meta-chip">
            <i class="dot" :class="{ 'is-warn': health?.status !== 'ok' }"></i>
            {{ health ? (health.status === 'ok' ? '服务正常' : `后端 ${health.status}`) : '后端未连接' }}
          </span>
          <span v-if="health?.llm_configured" class="meta-chip is-muted">DeepSeek</span>
          <span v-if="health" class="meta-chip is-muted">{{ health.graph.agent_node_count }} Agent 节点</span>
          <span v-if="auth.user" class="meta-chip is-brand" style="cursor: pointer" title="点击修改身份信息" @click="openProfile">
            {{ auth.roleLabel }} · {{ auth.displayName }}
          </span>
          <el-button link type="primary" @click="refresh">刷新</el-button>
          <el-button link type="danger" @click="handleLogout">退出</el-button>
        </div>
      </el-header>

      <NoticeBanner />

      <el-main class="app-main">
        <el-alert
          v-if="auth.isStaff && !auth.staffScopes.length"
          type="warning"
          :closable="false"
          show-icon
          style="margin-bottom: 12px"
          title="当前业务处理人账号尚未分配业务域，请联系管理员在「用户管理」中分配后再使用"
        />
        <router-view v-slot="{ Component }">
          <transition name="page-fade" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </el-main>
    </el-container>
  </el-container>

  <!-- N-20：身份画像补全（首次登录引导；不设置也可以，回答会说明本科/专科口径差异） -->
  <el-dialog v-model="profileVisible" title="补全身份信息" width="460px" :close-on-click-modal="false">
    <div class="muted" style="margin-bottom: 12px; font-size: 12px">
      学校部分规定分本科 / 专科口径（如学籍管理、培养方案）。补全后回答会优先引用对应条款；
      暂不设置也可以，系统会在答案中说明两者差异。
    </div>
    <el-form label-width="72px">
      <el-form-item label="学历">
        <el-radio-group v-model="profileForm.education_level">
          <el-radio label="undergraduate">本科</el-radio>
          <el-radio label="junior">专科</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="学院">
        <el-input v-model="profileForm.college" maxlength="64" placeholder="如：人工智能学院" />
      </el-form-item>
      <el-form-item label="年级">
        <el-input v-model="profileForm.grade" maxlength="16" placeholder="如：2024" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="dismissProfile">稍后再说</el-button>
      <el-button type="primary" :loading="profileSaving" @click="saveProfile">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  Bell,
  Calendar,
  ChatDotRound,
  ChatLineSquare,
  Clock,
  DataAnalysis,
  Document,
  InfoFilled,
  Monitor,
  Search,
  Suitcase,
  Tickets,
  Tools,
  UserFilled,
} from '@element-plus/icons-vue'
import NoticeBanner from './components/NoticeBanner.vue'
import emblem from './assets/wut-emblem.jpg'
import { fetchHealth } from './api/client'
import { useAuthStore } from './stores/auth'
import type { HealthInfo } from './types'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const health = ref<HealthInfo | null>(null)
const activeMenu = computed(() => route.fullPath)
const isLoginPage = computed(() => route.path === '/login')

async function refresh() {
  try {
    health.value = await fetchHealth()
  } catch {
    health.value = null
  }
}

async function handleLogout() {
  await auth.logout()
  router.push('/login')
}

// ---------------- N-20 身份画像 ----------------
const PROFILE_PROMPT_KEY = 'wut-profile-prompted'
const profileVisible = ref(false)
const profileSaving = ref(false)
const profileForm = ref({ education_level: 'undergraduate', college: '', grade: '' })

function openProfile() {
  const level = auth.user?.education_level
  profileForm.value = {
    education_level: level === 'junior' ? 'junior' : 'undergraduate',
    college: auth.user?.college || '',
    grade: auth.user?.grade || '',
  }
  profileVisible.value = true
}

function dismissProfile() {
  profileVisible.value = false
  sessionStorage.setItem(PROFILE_PROMPT_KEY, '1')
}

async function saveProfile() {
  profileSaving.value = true
  try {
    await auth.saveProfile({
      education_level: profileForm.value.education_level,
      college: profileForm.value.college.trim(),
      grade: profileForm.value.grade.trim(),
    })
    ElMessage.success('已保存，回答会优先引用对应学历的规定')
    profileVisible.value = false
  } catch (error: any) {
    ElMessage.error(`${error?.message || error}`)
  } finally {
    profileSaving.value = false
  }
}

onMounted(async () => {
  await refresh()
  if (auth.isLoggedIn) await auth.refreshMe()
  if (
    auth.isLoggedIn &&
    !auth.isAdmin &&
    !auth.isStaff &&
    auth.needsProfile &&
    !sessionStorage.getItem(PROFILE_PROMPT_KEY)
  ) {
    openProfile()
  }
})
</script>
