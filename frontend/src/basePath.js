// 部署子路径（如 dmstools.bendamotor.cn/cortexa）时由构建环境注入 VITE_APP_BASE（如 /cortexa/）；
// 根路径部署不注入，保持空串，历史行为不变。
export const APP_BASE = import.meta.env.VITE_APP_BASE || ''
