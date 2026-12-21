<template>
  <div class="panel panel-pad" style="height: 100%; overflow-y: auto">
    <div class="detail-head">
      <div>
        <div class="panel-title" style="margin-bottom: 4px">校园服务文档管理</div>
        <div class="muted">上传后自动解析「第X章 / 第N条」，写入 MySQL 元数据、Qdrant 向量和 Neo4j 图谱</div>
      </div>
      <div class="document-actions">
        <template v-if="canManageDocs">
          <el-input v-model="title" placeholder="自定义标题（可选）" clearable style="width: 200px" />
          <el-checkbox v-model="replace">同名覆盖</el-checkbox>
          <el-button type="primary" :loading="uploading" @click="pickFile">上传文档</el-button>
        </template>
        <el-tag v-else type="info" effect="plain">当前账号只读</el-tag>
        <el-button :loading="loading" @click="load">刷新</el-button>
        <input
          ref="fileInput"
          type="file"
          accept=".md,.txt,.pdf"
          style="display: none"
          @change="onFileChange"
        />
      </div>
    </div>

    <div class="doc-summary">
      <el-tag effect="plain" round>共 {{ documents.length }} 篇</el-tag>
      <el-tag effect="plain" round type="success">{{ totalChunks }} 条条款</el-tag>
      <el-tag v-if="typeSummary" effect="plain" round type="info">{{ typeSummary }}</el-tag>
      <span class="muted" style="font-size: 12px">
        点任意一行右侧「详情」可查看切分后的条款原文——问答只会在这些条款里找答案
      </span>
    </div>

    <el-alert type="info" :closable="false" show-icon style="margin-bottom: 16px">
      <template #title>上传说明</template>
      <div class="upload-hint">
        支持 <b>.md / .txt / 文字版 .pdf</b>；上传走原始字节流（不做 base64），服务端边收边落盘。<br />
        后端需要以真实模式运行（<code>VECTOR_MODE=qdrant</code> + Neo4j 已启动），首次入库会预热 BGE，可能较慢。<br />
        <span v-if="ocr.available" style="color: #15803d">
          ✓ 已启用 OCR（{{ ocr.engine }}）：扫描件 PDF 会自动识别后再入库，每页约 3-6 秒。
        </span>
        <span v-else-if="ocr.checked" style="color: #b45309">
          ⚠ 未检测到 OCR 引擎：扫描件 PDF 无法入库，请执行
          <code>pip install rapidocr_onnxruntime pillow</code> 后重启后端。
        </span>
        <span v-else>正在检测 OCR 引擎…</span>
      </div>
    </el-alert>

    <el-table v-loading="loading" :data="documents" stripe style="width: 100%">
      <el-table-column prop="id" label="ID" width="70" />
      <el-table-column prop="title" label="标题" min-width="220" show-overflow-tooltip />
      <el-table-column prop="file_name" label="文件名（点击预览）" min-width="200" show-overflow-tooltip>
        <template #default="{ row }">
          <el-link type="primary" :underline="false" @click="preview(row)">
            {{ row.file_name }}
          </el-link>
        </template>
      </el-table-column>
      <el-table-column prop="file_type" label="类型" width="90">
        <template #default="{ row }">
          <el-tag size="small" effect="plain">{{ (row.file_type || '').toUpperCase() }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="chunk_count" label="条款数" width="90" align="center" />
      <el-table-column prop="status" label="状态" width="100">
        <template #default="{ row }">
          <el-tag size="small" :type="row.status === 'done' ? 'success' : 'warning'">
            {{ row.status }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="created_at" label="上传时间" width="180" />
      <el-table-column v-if="canManageDocs" label="操作" width="100" fixed="right">
        <template #default="{ row }">
          <el-button link type="danger" :disabled="deletingId === row.id" @click="remove(row)">
            删除
          </el-button>
        </template>
      </el-table-column>
      <template #empty>
        <div class="muted" style="padding: 20px 0">还没有文档，先上传一份校规文件。</div>
      </template>
    </el-table>
  </div>
</template>

<script setup lang="ts">
import { computed, h, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { deleteDocument, fetchDocumentPreviewUrl, fetchDocuments, fetchOcrStatus, uploadDocumentRaw } from '../api/client'
import { useAuthStore } from '../stores/auth'
import type { DocumentItem, UploadResult } from '../types'

const auth = useAuthStore()
/** 管理员或带 knowledge 业务域的 staff 可上传/删除文档 */
const canManageDocs = computed(() => auth.hasScope('knowledge'))
/** OCR 引擎状态（动态检测，避免写死“需要安装”误导） */
const ocr = ref({ available: false, engine: '', hint: '', checked: false })
const documents = ref<DocumentItem[]>([])

const totalChunks = computed(() =>
  documents.value.reduce((sum, item) => sum + (item.chunk_count || 0), 0),
)
const typeSummary = computed(() => {
  const counter = new Map<string, number>()
  documents.value.forEach((item) => {
    const key = (item.file_type || 'md').toLowerCase()
    counter.set(key, (counter.get(key) || 0) + 1)
  })
  return Array.from(counter.entries())
    .map(([type, count]) => `${type} ${count}`)
    .join(' · ')
})
const loading = ref(false)
const uploading = ref(false)
const deletingId = ref<number | null>(null)
const title = ref('')
const replace = ref(true)
const fileInput = ref<HTMLInputElement | null>(null)

function pickFile() {
  if (!canManageDocs.value) {
    ElMessage.warning('仅管理员或知识库文档业务处理人可上传文档')
    return
  }
  fileInput.value?.click()
}

async function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  await upload(file)
}

async function upload(file: File) {
  if (!canManageDocs.value) {
    ElMessage.warning('仅管理员或知识库文档业务处理人可上传文档')
    return
  }
  uploading.value = true
  const lower = file.name.toLowerCase()
  try {
    if (!lower.endsWith('.pdf') && !lower.endsWith('.md') && !lower.endsWith('.txt')) {
      ElMessage.warning('只支持 .md / .txt / .pdf')
      return
    }
    // 统一走原始字节流：不再 FileReader → base64（20MB 文件可省掉近百兆内存）
    const result = await uploadDocumentRaw(file, {
      title: title.value.trim() || undefined,
      replace: replace.value,
    })
    title.value = ''
    await load()
    showDedupeReport(result)
  } catch (error: any) {
    ElMessage.error(`入库失败：${error?.message || error}`)
  } finally {
    uploading.value = false
  }
}

async function load() {
  loading.value = true
  try {
    documents.value = await fetchDocuments()
  } catch (error: any) {
    ElMessage.error(`加载文档失败：${error?.message || error}`)
  } finally {
    loading.value = false
  }
}

/** 上传后的去重报告：告诉管理员这次新增了哪些条例、跳过了哪些重复 */
async function showDedupeReport(result: UploadResult) {
  const info = result.dedupe
  if (!info) {
    ElMessage.success(`入库成功：#${result.document_id} ${result.title}，共 ${result.chunk_count} 条`)
    return
  }

  const blocks: any[] = [
    h(
      'p',
      { style: 'margin:0 0 10px;font-size:13px;color:#374151' },
      `解析出 ${info.total} 条条款：新增 ${info.added} 条，跳过重复 ${info.duplicates} 条。`,
    ),
  ]
  if (info.skipped_all) {
    blocks.push(
      h(
        'p',
        { style: 'margin:0 0 8px;color:#b45309;font-size:13px' },
        '全部条款均已在库中，本次没有新增内容（未创建重复文档）。',
      ),
    )
  }
  const items = info.added_items.slice(0, 20)
  if (items.length) {
    blocks.push(
      h(
        'div',
        { style: 'max-height:280px;overflow:auto;font-size:13px;line-height:1.7' },
        items.map((item, index) =>
          h(
            'div',
            { style: 'padding:4px 0;border-bottom:1px dashed #eef2f7' },
            `${index + 1}. ${item.label}：${item.snippet}`,
          ),
        ),
      ),
    )
  }
  if (info.added_items.length > items.length) {
    blocks.push(
      h(
        'p',
        { style: 'margin:8px 0 0;font-size:12px;color:#6b7280' },
        `… 另有 ${info.added_items.length - items.length} 条新增条例未展示`,
      ),
    )
  }

  await ElMessageBox.alert(h('div', blocks), info.skipped_all ? '未新增条例' : '本次新增条例', {
    confirmButtonText: '知道了',
    customStyle: { maxWidth: '560px' },
  }).catch(() => {})
}

/** 在线预览原件：fetch 带 token 拉字节流 → objectURL 新窗口打开（只读） */
const previewingId = ref(0)
async function preview(row: DocumentItem) {
  if (previewingId.value) return
  previewingId.value = row.id
  try {
    const url = await fetchDocumentPreviewUrl(row.id)
    window.open(url, '_blank', 'noopener')
    // 延迟回收，给新窗口加载留时间
    setTimeout(() => URL.revokeObjectURL(url), 60_000)
  } catch (error: any) {
    if (error?.unsupported) {
      ElMessageBox.alert(
        `「${row.file_name}」为 ${error.suffix || '该'} 类型，浏览器无法内嵌预览，请下载后查看。`,
        '暂不支持在线预览',
        { type: 'info' },
      )
    } else {
      ElMessage.error(`预览失败：${error?.message || error}`)
    }
  } finally {
    previewingId.value = 0
  }
}

async function remove(row: DocumentItem) {
  if (!canManageDocs.value) {
    ElMessage.warning('仅管理员或知识库文档业务处理人可删除文档')
    return
  }
  try {
    await ElMessageBox.confirm(
      `确定删除「${row.title}」吗？会同时清理 Qdrant 向量和 Neo4j 图谱。`,
      '删除文档',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  deletingId.value = row.id
  try {
    await deleteDocument(row.id)
    ElMessage.success('已删除')
    await load()
  } catch (error: any) {
    ElMessage.error(`删除失败：${error?.message || error}`)
  } finally {
    deletingId.value = null
  }
}

onMounted(load)

onMounted(async () => {
  try {
    const status = await fetchOcrStatus()
    ocr.value = { ...status, checked: true }
  } catch {
    ocr.value = { available: false, engine: '', hint: '', checked: true }
  }
})
</script>
