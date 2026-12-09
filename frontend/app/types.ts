export type BBox = [number, number, number, number];

export type ClaimSource = {
  source: string;
  page: number | null;
  bbox: BBox | null;
};

export type TextSegment = {
  type: "text";
  text: string;
};

export type ClaimSegment = {
  type: "claim";
  id: string;
  display: string;
  company: string;
  metric: string;
  period: string;
  basis: string;
  formula: string | null;
  sources: ClaimSource[];
};

export type Segment = TextSegment | ClaimSegment;

export type Passage = {
  source: string;
  page: number;
  bbox: BBox;
  text: string;
};

export type Answer = {
  verdict: "answered" | "not_found" | "unverified";
  segments: Segment[];
  passages: Passage[];
};

export type PdfTarget = {
  source: string;
  page: number | null;
  bbox: BBox | null;
};
