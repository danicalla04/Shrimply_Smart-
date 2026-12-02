import { authService } from './auth'
import API_BASE from './apiConfig'

export async function fetchAlerts(page = 1, pageSize = 20, filter = 'all') {
  const params = new URLSearchParams({ page, page_size: pageSize })
  if (filter === 'unread') params.set('read', 'false')
  if (filter === 'read') params.set('read', 'true')
  if (filter === 'critical' || filter === 'warning') params.set('severity', filter)
  const response = await authService.apiCall(`${API_BASE}/alerts/?${params}`)
  if (response && typeof response.json === 'function') {
    const contentType = response.headers?.get('content-type') || ''
    if (!contentType.includes('application/json')) throw new Error(`Alerts API returned HTTP ${response.status} instead of JSON`)
    const data = await response.json()
    if (!response.ok) throw new Error(data?.detail || data?.error || `Alerts API returned HTTP ${response.status}`)
    if (data && 'results' in data) return data
    if (Array.isArray(data)) return { count: data.length, results: data, next: null, previous: null }
    throw new Error('Alerts API returned an unexpected response')
  }
  const data = response?.data
  if (data && typeof data === 'object' && 'results' in data) return data
  if (Array.isArray(data)) return { count: data.length, results: data, next: null, previous: null }
  throw new Error('Could not load alerts from the server')
}

export async function fetchAlertHistorySummary() {
  const response = await authService.apiCall(`${API_BASE}/alerts/history_summary/`)
  if (response && typeof response.json === 'function') {
    if (!response.ok) throw new Error(`Alert counts failed (${response.status})`)
    return response.json()
  }
  return response?.data || {}
}

export async function fetchUnresolvedAlerts() {
  try {
    const response = await authService.apiCall(`${API_BASE}/alerts/unresolved/`)
    if (response && typeof response.json === 'function') {
      return await response.json()
    }
    return response?.data || []
  } catch (error) {
    console.error('Failed to fetch unresolved alerts:', error)
    return []
  }
}

export async function fetchActiveAlerts() {
  try {
    const response = await authService.apiCall(`${API_BASE}/alerts/active/`)
    if (response && typeof response.json === 'function') {
      return await response.json()
    }
    return response?.data || []
  } catch (error) {
    console.error('Failed to fetch active alerts:', error)
    return []
  }
}

export async function fetchAlertSummary() {
  try {
    const response = await authService.apiCall(`${API_BASE}/alerts/summary/`)
    if (response && typeof response.json === 'function') {
      return await response.json()
    }
    return response?.data || { total: 0, critical: 0, warning: 0, low: 0 }
  } catch (error) {
    console.error('Failed to fetch alert summary:', error)
    return { total: 0, critical: 0, warning: 0, low: 0 }
  }
}

export async function fetchAlertsByParameter(parameter, days = 7) {
  try {
    const response = await authService.apiCall(
      `${API_BASE}/alerts/by_parameter/?parameter=${parameter}&days=${days}`
    )
    if (response && typeof response.json === 'function') {
      return await response.json()
    }
    return response?.data || { alerts: [] }
  } catch (error) {
    console.error(`Failed to fetch ${parameter} alerts:`, error)
    return { alerts: [] }
  }
}

export async function deleteAlert(id) {
  try {
    const response = await authService.apiCall(`${API_BASE}/alerts/${id}/`, {
      method: 'DELETE',
    })
    if (!response.ok) {
      throw new Error(`Delete failed (${response.status})`)
    }
    if (response.status !== 204 && typeof response.json === 'function') {
      try { return await response.json() } catch { return {} }
    }
    return {}
  } catch (error) {
    console.error('Failed to delete alert:', error)
    throw error
  }
}

export async function resolveAlert(id) {
  try {
    const response = await authService.apiCall(`${API_BASE}/alerts/${id}/resolve/`, {
      method: 'POST',
    })
    if (response && typeof response.json === 'function') {
      return await response.json()
    }
    return response?.data || {}
  } catch (error) {
    console.error('Failed to resolve alert:', error)
    throw error
  }
}

export async function resolveAllAlerts(parameter = null) {
  try {
    const response = await authService.apiCall(`${API_BASE}/alerts/resolve_all/`, {
      method: 'POST',
      body: JSON.stringify({ parameter })
    })
    if (response && typeof response.json === 'function') {
      return await response.json()
    }
    return response?.data || {}
  } catch (error) {
    console.error('Failed to resolve all alerts:', error)
    throw error
  }
}

export async function checkThresholds() {
  try {
    const response = await authService.apiCall(`${API_BASE}/sensors/check_thresholds/`)
    if (response && typeof response.json === 'function') {
      return await response.json()
    }
    return response?.data || {}
  } catch (error) {
    console.error('Failed to check thresholds:', error)
    return {}
  }
}
