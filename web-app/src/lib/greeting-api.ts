/**
 * Backend-backed greeting flow. Every screen reads and writes durable state:
 * project / payment / generation / delivery identifiers are stored with the
 * greeting so a reload resumes the real operation instead of a timer.
 */
import { apiFetch } from "./api"
import type { Greeting } from "@/types"

export interface ProjectDTO {
  id: string
  price_rub: number
  paid_rub: number
  status: string
}

export interface PaymentDTO {
  id: string
  status: string
  amount_rub: number
  bonus_amount_rub: number
  confirmation_url?: string | null
  paid_at?: string | null
}

export interface GenerationDTO {
  id: string
  status: string
  progress: number
  current_step?: string | null
  error_code?: string | null
  error_message?: string | null
  video_url?: string | null
  thumbnail_url?: string | null
  preview_url?: string | null
  preview_thumbnail_url?: string | null
  duration_sec?: number | null
}

export interface DeliveryDTO {
  id: string
  project_id: string
  status: string
  public_url?: string | null
}

export interface PublicShareDTO {
  project_id: string
  status: string
  video_url?: string | null
  thumbnail_url?: string | null
  duration_sec?: number | null
  width?: number | null
  height?: number | null
}

interface WalletDTO {
  bonus_balance: number
  balance_rub: number
}

function post<T>(path: string, body: unknown, idempotencyKey?: string): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" }
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey
  return apiFetch<T>(path, { method: "POST", headers, body: JSON.stringify(body) })
}

export function getProject(projectId: string): Promise<ProjectDTO> {
  return apiFetch<ProjectDTO>(`/projects/${projectId}`)
}

export function getWallet(): Promise<WalletDTO> {
  return apiFetch<WalletDTO>("/payments/wallet")
}

export async function ensureRecipient(greeting: Greeting): Promise<string> {
  if (greeting.recipientBackendId) return greeting.recipientBackendId
  const [first_name, ...rest] = (greeting.recipientName || "Друг").trim().split(/\s+/)
  const created = await post<{ id: string }>("/recipients", {
    first_name,
    last_name: rest.join(" ") || null,
    relationship: greeting.relationship || null,
    interests: greeting.interests || [],
    traits: greeting.personality || [],
    notes: greeting.customNotes || null,
  })
  return created.id
}

export async function ensureProject(greeting: Greeting): Promise<string> {
  if (greeting.projectId) return greeting.projectId
  const recipientId = await ensureRecipient(greeting)
  const created = await post<ProjectDTO>("/projects", {
    recipient_id: recipientId,
    occasion_code: greeting.occasion || "custom",
    title: `Поздравление для ${greeting.recipientName || "друга"}`,
  })
  const projectId = created.id
  await apiFetch(`/projects/${projectId}/brief`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      status: "completed",
      occasion_text: greeting.occasion || null,
      sender_role: "sender",
      recipient_role: greeting.relationship || null,
      relationship: null,
      relationship_text: greeting.relationship || null,
      desired_mood: greeting.mood || null,
      desired_length_sec: 6,
      hobbies_text: (greeting.interests || []).join(", "),
      character_traits: (greeting.personality || []).join(", "),
      inside_joke: greeting.customNotes || null,
      sender_message: greeting.greetingText?.text || null,
      selected_options: { conceptId: greeting.selectedConceptId || null, mood: greeting.mood },
    }),
  })
  return projectId
}

export function createPayment(
  projectId: string,
  idempotencyKey: string,
): Promise<PaymentDTO> {
  return post<PaymentDTO>(
    `/payments/projects/${projectId}`,
    { method: "bank_card" },
    idempotencyKey,
  )
}

export function getPayment(paymentId: string): Promise<PaymentDTO> {
  return apiFetch<PaymentDTO>(`/payments/${paymentId}`)
}

export function startGeneration(
  projectId: string,
  approvedScript: string,
  idempotencyKey: string,
): Promise<GenerationDTO> {
  return post<GenerationDTO>(
    `/generations/projects/${projectId}`,
    {
      approved_script: approvedScript,
      variables: { image_url: null, prompt: approvedScript },
    },
    idempotencyKey,
  )
}

export function getGeneration(generationId: string): Promise<GenerationDTO> {
  return apiFetch<GenerationDTO>(`/generations/${generationId}`)
}

export function createDelivery(projectId: string, password?: string): Promise<DeliveryDTO> {
  return post<DeliveryDTO>(`/delivery/projects/${projectId}`, {
    channel: "link",
    destination: null,
    expires_in_days: 30,
    password: password || null,
  })
}

export function getPublicShare(token: string): Promise<PublicShareDTO> {
  return apiFetch<PublicShareDTO>(`/share/${encodeURIComponent(token)}`)
}

export function accessProtectedShare(token: string, password: string): Promise<PublicShareDTO> {
  return post<PublicShareDTO>(`/share/${encodeURIComponent(token)}/access`, { password })
}
