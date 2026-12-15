/** Query and harvest response types, aliased from the generated API
schema (source: backend routers/mapper/{query,harvest}.py). */

import type { components } from "@/lib/api-types";

type Schemas = components["schemas"];

export type PreviewOut = Schemas["PreviewOut"];
export type TermCount = Schemas["TermCountOut"];
export type BlockCount = Schemas["BlockCountOut"];
export type MissedCore = Schemas["MissedCoreOut"];
export type YearCount = Schemas["YearCountOut"];
export type CountsOut = Schemas["CountsOut"];
export type SuggestionTerm = Schemas["SuggestionTermOut"];
export type SuggestionsOut = Schemas["SuggestionsOut"];
export type DialectQueryOut = Schemas["DialectQueryOut"];
export type PriceOut = Schemas["PriceOut"];
export type HarvestOut = Schemas["HarvestOut"];
