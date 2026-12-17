import axios from "axios"
import { API } from "./base"

export function getAccountImpact(id) {
  return axios.get(`${API}/api/accounts/${id}/impact`)
}

export function getAccounts() {
  return axios.get(`${API}/api/accounts`)
}

export function getAccountOptions() {
  return axios.get(`${API}/api/options/accounts`)
}

export function createAccount(data) {
  return axios.post(`${API}/api/accounts`, data)
}

export function startAccountLogin(data) {
  return axios.post(`${API}/api/accounts/login/start`, data)
}

export function verifyAccountLogin(data) {
  return axios.post(`${API}/api/accounts/login/verify`, data)
}

export function updateAccount(id, data) {
  return axios.put(`${API}/api/accounts/${id}`, data)
}

export function getInboxPreferences(accountId) {
  return axios.get(`${API}/api/accounts/${accountId}/reply-settings`)
}

export function saveInboxPreferences(accountId, { phrases }) {
  return axios.put(`${API}/api/accounts/${accountId}/reply-settings`, { phrases })
}

export function uploadPhraseMedia(accountId, file) {
  const data = new FormData()
  data.append("file", file)
  return axios.post(`${API}/api/accounts/${accountId}/reply-settings/media`, data, { timeout: 120000 })
}

export function removeAccount(id) {
  return axios.delete(`${API}/api/accounts/${id}`)
}
