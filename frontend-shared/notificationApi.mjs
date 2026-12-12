export function notificationApi(http, base = "") {
  const path = base + "/api/notification-settings"
  return {
    list: () => http.get(path),
    save: (id, data) => http.put(`${path}/${id}`, data),
    generate: id => http.post(`${path}/${id}/generate`),
    test: id => http.post(`${path}/${id}/test`),
  }
}
