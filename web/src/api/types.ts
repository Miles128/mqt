/** 契约类型：全部取自后端 OpenAPI（npm run gen:api），避免字段漂移。 */

import type { components } from "../api-types";

type S = components["schemas"];

// 行情
export type Bar = S["BarOut"];
export type SymbolStatus = S["SymbolStatusOut"];

// 策略与回测
export type StrategyParam = S["StrategyParam"];
export type StrategyInfo = S["StrategyInfo"];
export type Trade = S["Trade"];
export type MonthlyRow = S["MonthlyRow"];
export type TimePoint = S["TimePoint"];
export type BacktestResult = S["BacktestResult"];
export type RunInfo = S["RunInfo"];
export type ParamScanResult = S["ParamScanResult"];

// 因子与板块
export type FactorParamInfo = S["FactorParamInfo"];
export type FactorInfo = S["FactorInfo"];
export type BoardInfo = S["BoardInfo"];
export type RotationRow = S["RotationRow"];
export type FactorPreview = S["FactorPreviewResult"];
export type SavedStrategyInfo = S["SavedStrategyInfo"];
export type StrategiesResponse = S["StrategiesResponse"];

// 研究
export type IcReport = S["IcReport"];
export type DiscoveryCandidate = S["DiscoveryCandidate"];
export type MlModelInfo = S["MlModelInfo"];
export type MlReport = S["MlReport"];
export type ResearchOverview = S["ResearchOverview"];

// 挖掘与后台任务
export type MarketStatus = S["MarketStatus"];
export type CrossIcRow = S["CrossIcRow"];
export type CrossCacheInfo = S["CrossCacheInfo"];
export type CrossIcResult = S["CrossIcResult"];
export type SavedLearnedInfo = S["SavedLearnedInfo"];
export type CrossMlResult = S["CrossMlResult"];
export type MiningTaskInfo = S["MiningTaskInfo"];
export type ComboResult = S["ComboResult"];
export type RefineCluster = S["RefineCluster"];
export type RefineResult = S["RefineResult"];
export type OrthoRow = S["OrthoRow"];
export type OrthoResult = S["OrthoResult"];
export type DeepFactorResult = S["DeepFactorResult"];
export type LearnedFactorInfo = S["LearnedFactorInfo"];
export type MetronResult = S["MetronResult"];

// 交易工具
export type ScreenRow = S["ScreenRow"];
export type ScreenResult = S["ScreenResult"];
export type PortfolioResult = S["PortfolioResult"];
export type PaperState = S["PaperState"];
