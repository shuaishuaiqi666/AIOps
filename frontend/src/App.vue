<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { opsApi } from './api/ops'

const health = ref({ status: 'loading', llm_configured: false })
const alerts = ref([])
const selectedAlertId = ref(null)
const currentRun = ref(null)
const streamTrace = ref([])
const streamEvidence = ref([])
const streamFinal = ref(null)
const isStreaming = ref(false)

const approvals = ref([])
const audits = ref([])
const ontologyInfo = ref(null)
const rightTab = ref('approvals')
const showManualModal = ref(false)
const submitting = ref(false)
const toast = ref('')

const manualForm = ref({
  alert_name: 'NginxHigh5xx',
  severity: 'critical',
  service: 'nginx-gateway',
  summary: 'nginx-gateway 出现连续 502 Bad Gateway 错误',
  raw_log:
    '2026/12/29 19:40:11 [error] connect() failed (111: Connection refused) while connecting to upstream Authorization: Bearer sk-demo-secret-123456',
})

let activeEventSource = null

const pendingCount = computed(
  () => approvals.value.filter((a) => a.approval_status === 'pending').length
)

function notify(msg) {
  toast.value = msg
  setTimeout(() => {
    if (toast.value === msg) toast.value = ''
  }, 3500)
}

async function refreshAll() {
  try {
    const [h, al, ap, au, ont] = await Promise.all([
      opsApi.health(),
      opsApi.listAlerts(),
      opsApi.listApprovals(),
      opsApi.listAudits(),
      opsApi.ontologyCheck(),
    ])
    health.value = h
    alerts.value = al.alerts || []
    approvals.value = ap.approvals || []
    audits.value = au.audits || []
    ontologyInfo.value = ont

    if (!selectedAlertId.value && alerts.value.length > 0) {
      await selectAlert(alerts.value[0].id, false)
    }
  } catch (err) {
    notify(`加载失败: ${err.message}`)
  }
}

async function selectAlert(alertId, replaySse = true) {
  selectedAlertId.value = alertId
  if (activeEventSource) {
    activeEventSource.close()
    activeEventSource = null
  }
  const detail = await opsApi.alertDetail(alertId)
  const latestRun = detail.runs?.[0] || null
  currentRun.value = latestRun
  if (!latestRun) {
    streamTrace.value = []
    streamEvidence.value = []
    streamFinal.value = null
    return
  }

  if (!replaySse) {
    streamTrace.value = latestRun.trace || []
    streamEvidence.value = latestRun.evidence || []
    streamFinal.value = latestRun.report || null
    isStreaming.value = false
    return
  }

  streamTrace.value = []
  streamEvidence.value = []
  streamFinal.value = null
  isStreaming.value = true
  activeEventSource = opsApi.streamRun(latestRun.id, {
    onTrace: (step) => streamTrace.value.push(step),
    onEvidence: (ev) => streamEvidence.value.push(ev),
    onFinal: (rep) => {
      streamFinal.value = rep
    },
    onDone: () => {
      isStreaming.value = false
    },
  })
}

async function runPreset(key) {
  const presets = {
    nginx_502: {
      alert_name: 'NginxHigh5xx',
      severity: 'critical',
      service: 'nginx-gateway',
      summary: 'nginx-gateway 出现连续 502 Bad Gateway 错误，错误率 42%',
      raw_log:
        '2026/12/29 19:40:11 [error] connect() failed (111: Connection refused) while connecting to upstream http://ops-demo-api:8001 Authorization: Bearer sk-live-secret-998877\nFATAL [demo-api] Process killed by OOM killer (exit_code=137) oom_killed=true',
    },
    crashloop: {
      alert_name: 'ContainerCrashLoop',
      severity: 'critical',
      service: 'demo-api',
      summary: 'ops-demo-api 10 分钟内连续重启 6 次 (CrashLoopBackOff)',
      raw_log:
        '2026-12-29 19:45:01 ERROR [demo-api] Startup failed: missing required env DATABASE_URL (db_password=secret_pw_001)\nProcess exited with exit_code=1',
    },
    unknown: {
      alert_name: 'UnknownMysteryAlert',
      severity: 'warning',
      service: 'unregistered-service',
      summary: '未登记服务的偶发未知告警（测试反幻觉拒答护栏）',
      raw_log: '',
    },
  }
  await triggerDiagnosis(presets[key])
}

async function triggerDiagnosis(payload) {
  submitting.value = true
  try {
    const res = await opsApi.manualDiagnose(payload)
    showManualModal.value = false
    await refreshAll()
    await selectAlert(res.alert.id, true)
    notify(`已完成诊断 Run #${res.run.id} (${res.run.status})`)
  } catch (err) {
    notify(`诊断触发失败: ${err.message}`)
  } finally {
    submitting.value = false
  }
}

async function handleApproval(id, decision) {
  try {
    const res = await opsApi.decideApproval(id, decision)
    notify(`审批单 #${id} -> ${res.approval_status}`)
    await refreshAll()
  } catch (err) {
    notify(`审批操作失败: ${err.message}`)
  }
}

function statusBadge(st) {
  const map = {
    diagnosed: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
    inconclusive: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
    firing: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
    pending: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
    executed: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
    rejected: 'bg-slate-600/30 text-slate-300 border-slate-500/30',
  }
  return map[st] || 'bg-slate-700/40 text-slate-300 border-slate-600'
}

onMounted(refreshAll)
onBeforeUnmount(() => {
  if (activeEventSource) activeEventSource.close()
})
</script>

<template>
  <div class="min-h-screen flex flex-col bg-slate-950 text-slate-100">
    <!-- Top Header -->
    <header class="border-b border-slate-800 bg-slate-900/80 backdrop-blur px-5 py-3 flex flex-wrap items-center justify-between gap-3">
      <div class="flex items-center gap-3">
        <div class="w-8 h-8 rounded-lg bg-cyan-500/20 border border-cyan-400/40 flex items-center justify-center text-cyan-300 font-bold">
          AI
        </div>
        <div>
          <h1 class="text-base font-semibold tracking-tight text-white">AIOps 智能告警诊断与多智能体工作台</h1>
          <p class="text-xs text-slate-400">
            LangGraph 编排式多智能体 · Python MCP 只读工具 · Agent Skills · 轻量本体 · LanceDB 情景记忆
          </p>
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-2 text-xs">
        <span class="px-2.5 py-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 text-emerald-300">
          MCP 只读保护
        </span>
        <span class="px-2.5 py-1 rounded-full border border-cyan-500/30 bg-cyan-500/10 text-cyan-300">
          {{ health.llm_configured ? `LLM 在线推理 (${health.llm_model || 'glm-5.3-flash'})` : '确定性证据推理 (Demo)' }}
        </span>
        <span
          v-if="ontologyInfo"
          class="px-2.5 py-1 rounded-full border border-indigo-500/30 bg-indigo-500/10 text-indigo-300"
        >
          本体完整度 {{ ontologyInfo.validation.completeness_pct }}% · {{ ontologyInfo.skills.length }} Skills
        </span>
        <button
          @click="showManualModal = true"
          class="px-3 py-1.5 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white font-medium cursor-pointer"
        >
          + 手动诊断 / 脱敏测试
        </button>
      </div>
    </header>

    <!-- Quick Demo Bar -->
    <div class="border-b border-slate-800/80 bg-slate-900/40 px-5 py-2 flex flex-wrap items-center gap-2 text-xs">
      <span class="text-slate-400 font-medium">一键故障演练：</span>
      <button
        :disabled="submitting"
        @click="runPreset('nginx_502')"
        class="px-2.5 py-1 rounded bg-rose-500/15 hover:bg-rose-500/25 border border-rose-500/30 text-rose-200 cursor-pointer disabled:opacity-50"
      >
        模拟 Nginx 502 + 上游 OOM (含密钥脱敏)
      </button>
      <button
        :disabled="submitting"
        @click="runPreset('crashloop')"
        class="px-2.5 py-1 rounded bg-orange-500/15 hover:bg-orange-500/25 border border-orange-500/30 text-orange-200 cursor-pointer disabled:opacity-50"
      >
        模拟容器 CrashLoop (缺环境变量)
      </button>
      <button
        :disabled="submitting"
        @click="runPreset('unknown')"
        class="px-2.5 py-1 rounded bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/30 text-amber-200 cursor-pointer disabled:opacity-50"
      >
        模拟未知告警 (反幻觉拒答)
      </button>
      <button
        @click="refreshAll"
        class="ml-auto px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
      >
        刷新数据
      </button>
    </div>

    <div v-if="toast" class="fixed bottom-4 right-4 z-50 px-4 py-2 rounded-lg bg-cyan-600 text-white text-sm shadow-lg">
      {{ toast }}
    </div>

    <!-- Three Column Workbench -->
    <main class="flex-1 grid grid-cols-1 lg:grid-cols-12 gap-4 p-4 overflow-hidden">
      <!-- Left: Alerts List -->
      <section class="lg:col-span-3 bg-slate-900 border border-slate-800 rounded-xl flex flex-col overflow-hidden max-h-[82vh]">
        <div class="px-4 py-3 border-b border-slate-800 flex items-center justify-between">
          <h2 class="text-sm font-semibold text-slate-200">告警事件流 ({{ alerts.length }})</h2>
          <span class="text-[11px] text-slate-400">支持指纹去重</span>
        </div>
        <div class="flex-1 overflow-y-auto divide-y divide-slate-800/70">
          <div
            v-for="a in alerts"
            :key="a.id"
            @click="selectAlert(a.id, true)"
            :class="[
              'p-3.5 cursor-pointer transition-colors',
              selectedAlertId === a.id ? 'bg-cyan-500/10 border-l-2 border-cyan-400' : 'hover:bg-slate-800/50',
            ]"
          >
            <div class="flex items-center justify-between gap-2 mb-1">
              <span class="font-medium text-sm text-white truncate">{{ a.alert_name }}</span>
              <span :class="['text-[11px] px-2 py-0.5 rounded-full border', statusBadge(a.status)]">
                {{ a.status }}
              </span>
            </div>
            <p class="text-xs text-slate-400 line-clamp-2 mb-2">{{ a.summary }}</p>
            <div class="flex items-center justify-between text-[11px] text-slate-500">
              <span>服务: {{ a.service || '未知' }}</span>
              <span class="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">命中 ×{{ a.hit_count }}</span>
            </div>
          </div>
          <div v-if="alerts.length === 0" class="p-8 text-center text-xs text-slate-500">
            暂无告警，点击上方「一键故障演练」立即体验
          </div>
        </div>
      </section>

      <!-- Center: Live SSE Trace + Diagnosis Report + Evidence -->
      <section class="lg:col-span-5 bg-slate-900 border border-slate-800 rounded-xl flex flex-col overflow-hidden max-h-[82vh]">
        <div class="px-4 py-3 border-b border-slate-800 flex items-center justify-between">
          <div class="flex items-center gap-2">
            <h2 class="text-sm font-semibold text-slate-200">多智能体 SSE 实时诊断轨迹</h2>
            <span v-if="isStreaming" class="text-[11px] text-cyan-300 animate-pulse">● 流式推送中</span>
          </div>
          <span v-if="currentRun" class="text-[11px] text-slate-400">
            Run #{{ currentRun.id }} · Skill: {{ currentRun.skill_name }} · {{ currentRun.duration_ms }}ms
          </span>
        </div>

        <div class="flex-1 overflow-y-auto p-4 space-y-4">
          <!-- Trace Timeline -->
          <div class="space-y-2.5">
            <div
              v-for="(step, idx) in streamTrace"
              :key="idx"
              class="p-3 rounded-lg bg-slate-950/80 border border-slate-800"
            >
              <div class="flex items-center gap-2 mb-1">
                <span class="text-[10px] uppercase tracking-wider px-1.5 py-0.5 rounded bg-cyan-500/20 text-cyan-300 font-semibold">
                  {{ step.stage }}
                </span>
                <span class="text-xs font-medium text-slate-200">{{ step.title }}</span>
              </div>
              <p class="text-xs text-slate-400 leading-relaxed break-all">{{ step.detail }}</p>
            </div>
          </div>

          <!-- Final Structured Report -->
          <div
            v-if="streamFinal"
            class="p-4 rounded-xl border bg-slate-950/90"
            :class="streamFinal.status === 'diagnosed' ? 'border-emerald-500/40' : 'border-amber-500/40'"
          >
            <div class="flex items-center justify-between gap-2 mb-2">
              <h3 class="text-sm font-semibold text-white">结构化根因诊断报告</h3>
              <span :class="['text-xs px-2 py-0.5 rounded-full border', statusBadge(streamFinal.status)]">
                {{ streamFinal.status }} · 置信度 {{ streamFinal.confidence }}
              </span>
            </div>
            <p class="text-xs text-slate-200 leading-relaxed mb-3">{{ streamFinal.root_cause }}</p>

            <div v-if="streamFinal.evidence_refs?.length" class="mb-3">
              <div class="text-[11px] text-slate-400 mb-1">绑定证据引用（反幻觉硬校验）:</div>
              <div class="flex flex-wrap gap-1.5">
                <span
                  v-for="refId in streamFinal.evidence_refs"
                  :key="refId"
                  class="px-2 py-0.5 text-xs rounded bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 font-mono"
                >
                  {{ refId }}
                </span>
              </div>
            </div>

            <div v-if="streamFinal.next_steps?.length" class="mb-3">
              <div class="text-[11px] text-slate-400 mb-1">建议排查 / 修复步骤:</div>
              <ol class="list-decimal list-inside space-y-1 text-xs text-slate-300">
                <li v-for="(s, i) in streamFinal.next_steps" :key="i">{{ s }}</li>
              </ol>
            </div>

            <div v-if="streamFinal.reasoning_summary" class="mb-3 p-2.5 rounded-lg bg-slate-900/90 border border-slate-800">
              <div class="text-[11px] text-indigo-300 mb-1">GLM 思考链摘要 (Thinking Mode):</div>
              <p class="text-[11px] text-slate-400 leading-relaxed whitespace-pre-wrap">{{ streamFinal.reasoning_summary }}</p>
            </div>

            <div v-if="streamFinal.guardrail_notes?.length" class="pt-2 border-t border-slate-800 text-[11px] text-cyan-300">
              护栏校验：{{ streamFinal.guardrail_notes.join('；') }}
            </div>
          </div>

          <!-- Evidence Chain -->
          <div v-if="streamEvidence.length" class="space-y-2">
            <h3 class="text-xs font-semibold text-slate-300 uppercase tracking-wider">MCP 只读证据链 (已脱敏)</h3>
            <div
              v-for="ev in streamEvidence"
              :key="ev.id"
              class="p-3 rounded-lg bg-slate-950 border border-slate-800 text-xs"
            >
              <div class="flex items-center justify-between gap-2 mb-1">
                <span class="font-mono font-bold text-cyan-300">{{ ev.id }}</span>
                <span class="font-mono text-[11px] text-slate-400 truncate">{{ ev.source }}</span>
              </div>
              <pre class="text-[11px] text-slate-300 whitespace-pre-wrap break-all font-mono">{{ ev.detail }}</pre>
            </div>
          </div>
        </div>
      </section>

      <!-- Right: Approvals / Ontology & Skills / Audit -->
      <section class="lg:col-span-4 bg-slate-900 border border-slate-800 rounded-xl flex flex-col overflow-hidden max-h-[82vh]">
        <div class="border-b border-slate-800 flex text-xs font-medium">
          <button
            @click="rightTab = 'approvals'"
            :class="[
              'flex-1 py-3 cursor-pointer border-b-2 transition-colors',
              rightTab === 'approvals' ? 'border-cyan-400 text-cyan-300 bg-slate-800/40' : 'border-transparent text-slate-400',
            ]"
          >
            人工审批 ({{ pendingCount }})
          </button>
          <button
            @click="rightTab = 'ontology'"
            :class="[
              'flex-1 py-3 cursor-pointer border-b-2 transition-colors',
              rightTab === 'ontology' ? 'border-cyan-400 text-cyan-300 bg-slate-800/40' : 'border-transparent text-slate-400',
            ]"
          >
            运维本体 & Skills
          </button>
          <button
            @click="rightTab = 'audits'"
            :class="[
              'flex-1 py-3 cursor-pointer border-b-2 transition-colors',
              rightTab === 'audits' ? 'border-cyan-400 text-cyan-300 bg-slate-800/40' : 'border-transparent text-slate-400',
            ]"
          >
            工具审计 ({{ audits.length }})
          </button>
        </div>

        <div class="flex-1 overflow-y-auto p-3.5 space-y-3">
          <!-- Tab 1: Approvals -->
          <template v-if="rightTab === 'approvals'">
            <div
              v-for="ap in approvals"
              :key="ap.id"
              class="p-3.5 rounded-lg bg-slate-950 border border-slate-800 space-y-2 text-xs"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="font-semibold text-white">#{{ ap.id }} {{ ap.tool_name }}</span>
                <span :class="['px-2 py-0.5 rounded-full border text-[11px]', statusBadge(ap.approval_status)]">
                  {{ ap.approval_status }}
                </span>
              </div>
              <p class="text-slate-400">来源告警：{{ ap.alert_name }} (Run #{{ ap.run_id }})</p>
              <p class="text-slate-300">{{ ap.reason }}</p>
              <pre class="p-2 rounded bg-slate-900 text-[11px] font-mono text-cyan-200">{{ JSON.stringify(ap.args) }}</pre>
              <div v-if="ap.approval_status === 'pending'" class="flex gap-2 pt-1">
                <button
                  @click="handleApproval(ap.id, 'approve')"
                  class="flex-1 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-medium cursor-pointer"
                >
                  批准执行
                </button>
                <button
                  @click="handleApproval(ap.id, 'reject')"
                  class="flex-1 py-1.5 rounded bg-slate-800 hover:bg-rose-600/80 text-slate-200 cursor-pointer"
                >
                  拒绝
                </button>
              </div>
              <p v-else-if="ap.execution_output" class="text-[11px] text-emerald-300 bg-emerald-500/10 p-2 rounded">
                {{ ap.execution_output }}
              </p>
            </div>
            <div v-if="approvals.length === 0" class="py-10 text-center text-xs text-slate-500">
              暂无高危审批单（只读诊断无需审批）
            </div>
          </template>

          <!-- Tab 2: Ontology & Skills -->
          <template v-else-if="rightTab === 'ontology' && ontologyInfo">
            <div class="p-3 rounded-lg bg-slate-950 border border-slate-800 text-xs space-y-1.5">
              <div class="font-semibold text-cyan-300">本体数据质量校验</div>
              <div class="text-slate-300">
                状态: {{ ontologyInfo.validation.valid ? '通过 (VALID)' : '异常' }} · 完整率:
                {{ ontologyInfo.validation.completeness_pct }}%
              </div>
              <div class="text-slate-400">
                Hosts: {{ ontologyInfo.validation.counts.hosts }} | Services:
                {{ ontologyInfo.validation.counts.services }} | Workloads:
                {{ ontologyInfo.validation.counts.workloads }} | Relations:
                {{ ontologyInfo.validation.counts.relations }}
              </div>
            </div>

            <div class="p-3 rounded-lg bg-slate-950 border border-slate-800 text-xs space-y-2">
              <div class="font-semibold text-white">服务拓扑依赖 & 近期变更</div>
              <div
                v-for="(rel, i) in ontologyInfo.ontology.relations"
                :key="i"
                class="font-mono text-[11px] text-slate-300 bg-slate-900 px-2 py-1 rounded"
              >
                {{ rel.source }} --[{{ rel.relation }}]--> {{ rel.target }}
              </div>
              <div class="pt-1 space-y-1">
                <div
                  v-for="chg in ontologyInfo.ontology.change_events"
                  :key="chg.id"
                  class="text-[11px] text-amber-200/90 bg-amber-500/10 px-2 py-1.5 rounded border border-amber-500/20"
                >
                  [{{ chg.service_id }}] {{ chg.summary }}
                </div>
              </div>
            </div>

            <div class="p-3 rounded-lg bg-slate-950 border border-slate-800 text-xs space-y-2">
              <div class="font-semibold text-white">渐进式 Agent Skills ({{ ontologyInfo.skills.length }})</div>
              <div v-for="sk in ontologyInfo.skills" :key="sk.name" class="p-2 rounded bg-slate-900 space-y-1">
                <div class="font-mono text-cyan-300">{{ sk.name }}</div>
                <div class="text-slate-400 text-[11px]">{{ sk.description }}</div>
              </div>
            </div>
          </template>

          <!-- Tab 3: Audits -->
          <template v-else-if="rightTab === 'audits'">
            <div
              v-for="au in audits"
              :key="au.id"
              class="p-2.5 rounded-lg bg-slate-950 border border-slate-800 text-xs space-y-1"
            >
              <div class="flex items-center justify-between">
                <span class="font-mono text-cyan-300">{{ au.tool_name }}</span>
                <span class="text-[11px] text-slate-400">{{ au.permission }} · {{ au.latency_ms }}ms</span>
              </div>
              <div class="text-[11px] text-slate-400 truncate">{{ au.output_summary }}</div>
            </div>
          </template>
        </div>
      </section>
    </main>

    <!-- Manual Diagnose Modal -->
    <div v-if="showManualModal" class="fixed inset-0 z-40 bg-black/70 flex items-center justify-center p-4">
      <div class="w-full max-w-lg bg-slate-900 border border-slate-700 rounded-xl p-5 space-y-3">
        <div class="flex items-center justify-between">
          <h3 class="text-sm font-semibold text-white">手动录入告警 / 日志（自动正则脱敏）</h3>
          <button @click="showManualModal = false" class="text-slate-400 hover:text-white cursor-pointer">✕</button>
        </div>
        <div class="grid grid-cols-2 gap-3 text-xs">
          <div>
            <label class="text-slate-400 block mb-1">告警名称</label>
            <input v-model="manualForm.alert_name" class="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-white" />
          </div>
          <div>
            <label class="text-slate-400 block mb-1">目标服务 (Ontology)</label>
            <input v-model="manualForm.service" class="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-white" />
          </div>
        </div>
        <div class="text-xs">
          <label class="text-slate-400 block mb-1">告警摘要</label>
          <input v-model="manualForm.summary" class="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-white" />
        </div>
        <div class="text-xs">
          <label class="text-slate-400 block mb-1">原始报错日志（含 Bearer Token / password 将自动脱敏）</label>
          <textarea v-model="manualForm.raw_log" rows="4" class="w-full px-2.5 py-1.5 rounded bg-slate-950 border border-slate-700 text-white font-mono"></textarea>
        </div>
        <div class="flex justify-end gap-2 pt-2">
          <button @click="showManualModal = false" class="px-3 py-1.5 rounded bg-slate-800 text-slate-300 text-xs cursor-pointer">取消</button>
          <button
            :disabled="submitting"
            @click="triggerDiagnosis(manualForm)"
            class="px-4 py-1.5 rounded bg-cyan-600 hover:bg-cyan-500 text-white text-xs font-medium cursor-pointer disabled:opacity-50"
          >
            {{ submitting ? '诊断中...' : '开始多智能体诊断' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
