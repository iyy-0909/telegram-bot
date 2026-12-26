export function requireSavedItem(response, expectedId, label) {
  const data = response?.data
  if (!data?.id || data.ok === false || (expectedId && String(data.id) !== String(expectedId))) {
    if (/not found/i.test(data?.message || "")) throw new Error(label + "已不存在，请刷新列表后重试")
    throw new Error(data?.message || "服务器未确认保存，请核对" + label)
  }
}

export function requireDeletedItem(response, label) {
  if (response?.data?.ok !== true) {
    if (/not found/i.test(response?.data?.message || "")) throw new Error(label + "已不存在，请刷新列表后重试")
    throw new Error(response?.data?.message || "服务器未确认删除，请核对" + label)
  }
}
