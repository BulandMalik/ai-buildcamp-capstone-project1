/** A box on a page: [x0, y0, x1, y1], each in [0, 1], origin at the top-left. */
export type BBox = [number, number, number, number];

/** Where a cited passage came from. `vision_model` values are approximate. */
export type ContentSource = "text_layer" | "ocr" | "vision_model";

/** A region picked in diagram mode: `page` is 1-based, `bbox` normalized like every box. */
export type SelectedRegion = { documentId: string; page: number; bbox: BBox; label?: string };
