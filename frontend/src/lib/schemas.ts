import { z } from "zod";

export const HealthResponseSchema = z.object({
  status: z.string(),
});

export type HealthResponse = z.infer<typeof HealthResponseSchema>;

export const FieldTypeSchema = z.enum([
  "text",
  "date",
  "number",
  "checkbox",
  "radio",
  "signature",
]);

export const FieldSourceSchema = z.enum(["vault", "voice", "manual", "missing"]);

export const BoundingBoxSchema = z.object({
  x1: z.number().min(0).max(1),
  y1: z.number().min(0).max(1),
  x2: z.number().min(0).max(1),
  y2: z.number().min(0).max(1),
  page: z.number().int().min(1).default(1),
});

export const FormFieldSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  type: FieldTypeSchema,
  options: z.array(z.string()).default([]),
  required: z.boolean().default(false),
  target_ref: z.string().min(1),
  bbox: BoundingBoxSchema.nullable().default(null),
  value: z.union([z.string(), z.boolean()]).nullable().default(null),
  confidence: z.number().min(0).max(1).default(0),
  source: FieldSourceSchema.default("missing"),
  source_snippet: z.string().nullable().default(null),
  is_reusable: z.boolean().default(false),
  explanation: z.string().nullable().default(null),
});

export const CanonicalFormSchema = z.object({
  form_id: z.string().min(1),
  title: z.string().min(1),
  source_type: z.enum(["acroform", "scanned_pdf", "image"]),
  original_filename: z.string().min(1),
  page_count: z.number().int().min(1).default(1),
  spoken_language: z.string().nullable().default(null),
  fields: z.array(FormFieldSchema).default([]),
});

export const ExtractFormResponseSchema = z.object({
  form_id: z.string().min(1),
  schema_data: CanonicalFormSchema,
  preview_url: z.string().min(1),
});

export const VoiceFillResponseSchema = z.object({
  schema_data: CanonicalFormSchema,
  transcript: z.string(),
  detected_language: z.string(),
  agent_reply: z.string(),
  audio_base64: z.string().nullable().default(null),
  mock_mode: z.boolean().default(false),
});

export const ExplainFieldResponseSchema = z.object({
  field_id: z.string(),
  explanation: z.string(),
  language_code: z.string().default("hinglish"),
  audio_base64: z.string().nullable().default(null),
  mock_mode: z.boolean().default(false),
});

export const VaultEntrySchema = z.object({
  key: z.string().min(1),
  label: z.string(),
  value: z.string(),
  updated_at: z.string().nullable().optional(),
});

export const VaultListResponseSchema = z.object({
  entries: z.array(VaultEntrySchema),
  has_signature: z.boolean(),
  preferred_language: z.string().default("hinglish"),
});

export const PREFERRED_LANGUAGE_OPTIONS = [
  { code: "hinglish", label: "Hinglish (Hindi in English script)" },
  { code: "en-IN", label: "English (India)" },
  { code: "hi-IN", label: "Hindi (हिन्दी)" },
  { code: "bn-IN", label: "Bengali (বাংলা)" },
  { code: "ta-IN", label: "Tamil (தமிழ்)" },
  { code: "te-IN", label: "Telugu (తెలుగు)" },
  { code: "mr-IN", label: "Marathi (मराठी)" },
  { code: "gu-IN", label: "Gujarati (ગુજરાતી)" },
  { code: "kn-IN", label: "Kannada (ಕನ್ನಡ)" },
  { code: "ml-IN", label: "Malayalam (മലയാളം)" },
  { code: "pa-IN", label: "Punjabi (ਪੰਜਾਬੀ)" },
  { code: "od-IN", label: "Odia (ଓଡ଼ିଆ)" },
] as const;

export const SignatureStatusResponseSchema = z.object({
  has_signature: z.boolean(),
});

export const SignatureMetaSchema = z.object({
  id: z.string().min(1),
  label: z.string().min(1),
  is_default: z.boolean(),
  created_at: z.string(),
});

export const SignatureListResponseSchema = z.object({
  signatures: z.array(SignatureMetaSchema),
});

export type SignatureMeta = z.infer<typeof SignatureMetaSchema>;

export const UserPublicSchema = z.object({
  id: z.string().min(1),
  email: z.string().min(1),
  full_name: z.string().default(""),
  preferred_language: z.string().default("hinglish"),
  has_signature: z.boolean().default(false),
});

export const AuthResponseSchema = z.object({
  user: UserPublicSchema,
  access_token: z.string().min(1),
  token_type: z.string().default("bearer"),
});

export const FormSummarySchema = z.object({
  form_id: z.string().min(1),
  title: z.string().min(1),
  original_filename: z.string().min(1),
  source_type: z.string().min(1),
  status: z.string().min(1),
  filled_count: z.number().int().min(0),
  total_count: z.number().int().min(0),
  created_at: z.string().min(1),
});

export const FormListResponseSchema = z.object({
  forms: z.array(FormSummarySchema),
});

export type FormSummary = z.infer<typeof FormSummarySchema>;
export type UserPublic = z.infer<typeof UserPublicSchema>;
export type FieldSource = z.infer<typeof FieldSourceSchema>;
export type FormField = z.infer<typeof FormFieldSchema>;
export type CanonicalForm = z.infer<typeof CanonicalFormSchema>;
export type ExtractFormResponse = z.infer<typeof ExtractFormResponseSchema>;
export type VoiceFillResponse = z.infer<typeof VoiceFillResponseSchema>;
export type VaultEntry = z.infer<typeof VaultEntrySchema>;

export { API_BASE_URL } from "./api";
