<template>
  <el-form-item label="审核状态" prop="review_status" :rules="reviewRules">
    <el-select v-model="review" placeholder="请选择审核状态">
      <el-option v-for="item in reviews" :key="item.value" :label="item.label" :value="item.value" />
    </el-select>
  </el-form-item>
  <el-form-item label="收录状态" prop="collection_status">
    <el-select v-model="collection">
      <el-option label="未知" value="unknown" />
      <el-option label="已收录" value="collected" />
      <el-option label="未收录" value="not_collected" />
    </el-select>
  </el-form-item>
</template>

<script>
const reviews = [
  { value: "reviewing", label: "审核中" },
  { value: "pending", label: "待审核" },
  { value: "rejected", label: "已拒绝" },
  { value: "approved", label: "已通过" },
]

export function submissionStatusFields(row) {
  // Legacy unknown reviews need an explicit choice, not a silent status change.
  return {
    review_status: row ? reviews.find(item => item.value === row.review_status)?.value || "" : "pending",
    collection_status: row?.collection_status || "unknown",
  }
}
</script>

<script setup>
const review = defineModel("review", { type: String, required: true })
const collection = defineModel("collection", { type: String, required: true })
const reviewRules = [{ required: true, message: "请选择审核状态", trigger: "change" }]
</script>
