/** API 入口：按领域拆分后统一导出，调用方仍从 `../api` 导入。
 *
 * - client：超时与错误归一化
 * - types：OpenAPI 契约类型
 * - market / strategies / factors / research / mining / trading：领域接口
 */

export * from "./types";
export * from "./market";
export * from "./strategies";
export * from "./system";
export * from "./factors";
export * from "./research";
export * from "./mining";
export * from "./trading";
export { request, LONG_TIMEOUT_MS } from "./client";
