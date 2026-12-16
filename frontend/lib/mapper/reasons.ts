/**
 * Plain-language wording of one result reason (ResultReason from the
 * results endpoint). Messages live in messages/en/mapperResults.json
 * under "reasons"; every view and the details panel word reasons here.
 */
import type { ResultReason } from "@/lib/mapper/results";

type Translate = (key: string, values?: Record<string, string | number>) => string;

/** `t` must be useTranslations("mapperResults"). */
export function reasonText(reason: ResultReason, t: Translate): string {
  const value =
    reason.kind === "similar" ? Math.round(reason.value * 100) : Math.round(reason.value);
  return t(`reasons.${reason.kind}`, { value, of: reason.of ?? 0 });
}
