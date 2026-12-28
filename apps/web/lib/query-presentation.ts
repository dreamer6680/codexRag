export type ConfidenceLevel = "high" | "medium" | "low" | "none";

export type EvidenceBanner = {
  className: string;
  label: string;
};

export function evidenceBanner(confidence: ConfidenceLevel, count: number): EvidenceBanner | null {
  if (count <= 0 || confidence === "none") return null;
  if (confidence === "high") {
    return {
      className: "border-[#c6e3dc] bg-[#edf7f4] text-[#14554d]",
      label: `检索到 ${count} 条高相关证据`,
    };
  }
  if (confidence === "medium") {
    return {
      className: "border-[#b9dcd4] bg-[#e6f4f1] text-[#187a6e]",
      label: `检索到 ${count} 条中等相关证据，请结合原文核验`,
    };
  }
  return {
    className: "border-[#edd9bd] bg-[#fdf7ef] text-[#9a5b13]",
    label: `检索到 ${count} 条相关性较弱的证据，请结合原文核验`,
  };
}
