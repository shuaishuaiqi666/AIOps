const BASE = ''

async function request(url, options = {}) {
  const resp = await fetch(`${BASE}${url}`, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  const data = await resp.json()
  if (!resp.ok) {
    throw new Error(data.error || `HTTP ${resp.status}`)
  }
  return data
}

export const opsApi = {
  health: () => request('/api/health/'),
  listAlerts: () => request('/api/alerts/'),
  alertDetail: (id) => request(`/api/alerts/${id}/`),
  manualDiagnose: (payload) =>
    request('/api/alerts/diagnose/', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listApprovals: () => request('/api/approvals/'),
  decideApproval: (id, decision, reviewer = 'sre-oncall') =>
    request(`/api/approvals/${id}/decide/`, {
      method: 'POST',
      body: JSON.stringify({ decision, reviewer }),
    }),
  listAudits: () => request('/api/audit-logs/'),
  ontologyCheck: () => request('/api/ontology/check/'),
  streamRun: (runId, handlers) => {
    const es = new EventSource(`${BASE}/api/runs/${runId}/stream/`)
    es.addEventListener('trace', (e) => handlers.onTrace?.(JSON.parse(e.data)))
    es.addEventListener('evidence', (e) => handlers.onEvidence?.(JSON.parse(e.data)))
    es.addEventListener('final', (e) => handlers.onFinal?.(JSON.parse(e.data)))
    es.addEventListener('done', () => {
      es.close()
      handlers.onDone?.()
    })
    es.onerror = () => {
      es.close()
      handlers.onDone?.()
    }
    return es
  },
}
