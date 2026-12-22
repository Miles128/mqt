/** 数据与系统维护：体检/schema/缓存/备份/基准/成分股/Parquet/压缩。 */

import type { components } from "../api-types";
import { jsonInit, longRequest, request } from "./client";

export function getSystemDoctor(): Promise<components["schemas"]["DoctorOut"]> {
  return longRequest("/api/v1/system/doctor");
}

export function getSystemSchema(): Promise<components["schemas"]["SchemaOut"]> {
  return request("/api/v1/system/schema");
}

export function getSystemCache(limit = 20): Promise<components["schemas"]["CacheReportOut"]> {
  return request(`/api/v1/system/cache?limit=${limit}`);
}

export function getSystemBackups(): Promise<components["schemas"]["BackupListOut"]> {
  return request("/api/v1/system/backups");
}

export function createSystemBackup(): Promise<components["schemas"]["BackupCreateOut"]> {
  return longRequest("/api/v1/system/backup", jsonInit("POST", {}));
}

export function refreshSystemBenchmark(start?: string): Promise<components["schemas"]["BenchmarkRefreshOut"]> {
  return longRequest("/api/v1/system/benchmark/refresh", jsonInit("POST", start ? { start } : {}));
}

export function getSystemConstituents(): Promise<components["schemas"]["ConstituentsOut"]> {
  return request("/api/v1/system/constituents");
}

export function refreshSystemConstituents(
  indices?: string[],
): Promise<components["schemas"]["ConstituentsRefreshOut"]> {
  return longRequest(
    "/api/v1/system/constituents/refresh",
    jsonInit("POST", indices ? { indices } : {}),
  );
}

export function exportSystemParquet(start?: string): Promise<components["schemas"]["ParquetExportOut"]> {
  return longRequest("/api/v1/system/parquet/export", jsonInit("POST", start ? { start } : {}));
}

export function compactSystem(vacuum = true, keepCache = 4): Promise<components["schemas"]["CompactOut"]> {
  return longRequest(
    "/api/v1/system/compact",
    jsonInit("POST", { vacuum, keep_cache: keepCache }),
  );
}
