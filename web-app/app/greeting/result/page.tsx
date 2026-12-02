"use client"

import { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { useTranslation } from "react-i18next"
import { ArrowLeft, Play, Share2, Star, PlusCircle, RefreshCw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { useAppStore } from "@/store/app-store"
import { getGeneration } from "@/lib/greeting-api"

export default function GreetingResultPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const { state, completeCurrentGreeting, updateCurrentGreeting } = useAppStore()
  const greeting = state.currentGreeting
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!greeting) {
      router.replace("/home")
      return
    }
    if (!greeting.generationId) return
    let cancelled = false
    getGeneration(greeting.generationId)
      .then((data) => {
        if (cancelled) return
        updateCurrentGreeting({
          videoUrl: data.video_url,
          thumbnailUrl: data.thumbnail_url,
          previewUrl: data.preview_url,
        })
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Не удалось обновить ссылку")
      })
    return () => {
      cancelled = true
    }
  }, [greeting?.generationId, greeting?.id, router, updateCurrentGreeting])

  if (!greeting) return null

  const refresh = async () => {
    if (!greeting.generationId) return
    setRefreshing(true)
    try {
      const data = await getGeneration(greeting.generationId)
      updateCurrentGreeting({
        videoUrl: data.video_url,
        thumbnailUrl: data.thumbnail_url,
        previewUrl: data.preview_url,
      })
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось обновить ссылку")
    } finally {
      setRefreshing(false)
    }
  }

  return (
    <div className="min-h-screen bg-background px-4 py-8">
      <div className="mx-auto max-w-2xl">
        <button onClick={() => router.back()} className="flex items-center text-sm text-muted-foreground hover:text-foreground mb-4">
          <ArrowLeft className="h-4 w-4 mr-1" />
          {t("common.back")}
        </button>
        <h1 className="text-2xl font-bold mb-2">{t("greeting.result.title")}</h1>
        <p className="text-muted-foreground mb-6">{t("greeting.result.subtitle")}</p>

        <Card className="mb-6">
          <CardContent className="py-6">
            {greeting.videoUrl ? (
              <video
                controls
                playsInline
                preload="metadata"
                poster={greeting.thumbnailUrl || undefined}
                className="w-full rounded-lg bg-black"
                src={greeting.videoUrl}
              />
            ) : (
              <div className="w-full aspect-video bg-muted rounded-lg flex items-center justify-center">
                <p className="text-sm text-muted-foreground">Видео ещё не доступно</p>
              </div>
            )}
            <Button variant="ghost" size="sm" className="mt-3" onClick={refresh} disabled={refreshing}>
              <RefreshCw className="h-4 w-4 mr-2" />
              {refreshing ? "Обновляем…" : "Обновить ссылку на видео"}
            </Button>
            {error && <p className="text-sm text-destructive" role="alert">{error}</p>}
          </CardContent>
        </Card>

        <div className="grid grid-cols-3 gap-3">
          <Button onClick={() => greeting.videoUrl && window.open(greeting.videoUrl, "_blank")} className="w-full flex items-center gap-2">
            <Play className="h-4 w-4" />
            {t("greeting.result.play")}
          </Button>
          <Button variant="outline" onClick={() => router.push("/greeting/share")} className="w-full flex items-center gap-2">
            <Share2 className="h-4 w-4" />
            {t("greeting.result.share")}
          </Button>
          <Button variant="secondary" onClick={() => router.push("/greeting/rating")} className="w-full flex items-center gap-2">
            <Star className="h-4 w-4" />
            {t("greeting.result.rate")}
          </Button>
        </div>

        <Button
          variant="outline"
          className="w-full mt-6"
          onClick={() => {
            completeCurrentGreeting()
            router.push("/greeting/new")
          }}
        >
          <PlusCircle className="h-4 w-4 mr-2" />
          {t("greeting.result.new_greeting")}
        </Button>
      </div>
    </div>
  )
}
