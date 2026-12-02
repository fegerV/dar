"use client"

import { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { useTranslation } from "react-i18next"
import { CheckCircle2, Loader2 } from "lucide-react"
import { Progress } from "@/components/ui/progress"
import { Button } from "@/components/ui/button"
import { useAppStore } from "@/store/app-store"
import { getGeneration, startGeneration } from "@/lib/greeting-api"

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

export default function GreetingGenerationPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const { state, updateCurrentGreeting } = useAppStore()
  const greeting = state.currentGreeting
  const [progress, setProgress] = useState(0)
  const [step, setStep] = useState<string>("script")
  const [error, setError] = useState<string | null>(null)

  const projectId = greeting?.projectId
  const generationId = greeting?.generationId
  const idempotencyKey = greeting?.idempotencyKey
  const script =
    greeting?.greetingText?.text?.trim() || `Поздравление для ${greeting?.recipientName || "друга"}`

  useEffect(() => {
    if (!projectId || !idempotencyKey) {
      router.replace("/greeting/review")
      return
    }
    let cancelled = false

    ;(async () => {
      try {
        let activeId = generationId
        if (!activeId) {
          const started = await startGeneration(
            projectId,
            script,
            `${idempotencyKey}:generation`,
          )
          if (cancelled) return
          activeId = started.id
          updateCurrentGreeting({ generationId: started.id })
        }

        // Progress and result come from the backend, never from a timer.
        for (let attempt = 0; attempt < 450 && !cancelled; attempt += 1) {
          const status = await getGeneration(activeId)
          if (cancelled) return
          setProgress(status.progress || 0)
          setStep(status.current_step || "processing")
          if (status.status === "completed") {
            updateCurrentGreeting({
              status: "completed",
              videoUrl: status.video_url,
              thumbnailUrl: status.thumbnail_url,
              previewUrl: status.preview_url,
            })
            router.push("/greeting/result")
            return
          }
          if (status.status === "failed" || status.status === "cancelled") {
            setError(
              status.error_message
                ? `${status.error_code || "generation_error"}: ${status.error_message}`
                : "Генерация не удалась",
            )
            return
          }
          await sleep(2000)
        }
        if (!cancelled) setError("Время ожидания генерации истекло")
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Ошибка генерации")
      }
    })()

    return () => {
      cancelled = true
    }
  }, [projectId, generationId, idempotencyKey, script, router, updateCurrentGreeting])

  return (
    <div className="min-h-screen bg-background px-4 py-8">
      <div className="mx-auto max-w-2xl">
        <div className="flex flex-col items-center justify-center py-12 space-y-6">
          <div className="h-16 w-16 rounded-full border-4 border-primary border-t-transparent animate-spin" />
          <h1 className="text-2xl font-bold">{t("greeting.generation.title")}</h1>
          <div className="w-full max-w-sm space-y-3">
            <Progress value={progress} />
            <p className="text-sm text-center text-muted-foreground">
              {t("greeting.generation.step") || "Этап"}: {step} — {progress}%
            </p>
          </div>
          <div className="flex flex-col gap-2 text-sm text-muted-foreground">
            {["script", "voice", "video", "preview"].map((code) => (
              <div key={code} className="flex items-center gap-2">
                {code === step ? (
                  <Loader2 className="h-4 w-4 animate-spin text-primary" />
                ) : (
                  <CheckCircle2 className="h-4 w-4 text-primary opacity-50" />
                )}
                <span>{code}</span>
              </div>
            ))}
          </div>
          {error && (
            <div className="flex flex-col items-center gap-3">
              <p className="text-sm text-destructive" role="alert">{error}</p>
              <Button onClick={() => router.push("/greeting/review")}>Вернуться к сценарию</Button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
