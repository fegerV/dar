"use client"

import { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { useTranslation } from "react-i18next"
import { ArrowLeft, MessageCircle, Send, Link2 } from "lucide-react"
import { Card, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { useAppStore } from "@/store/app-store"
import { accessProtectedShare, createDelivery } from "@/lib/greeting-api"

export default function GreetingSharePage() {
  const { t } = useTranslation()
  const router = useRouter()
  const { state, updateCurrentGreeting } = useAppStore()
  const greeting = state.currentGreeting
  const [password, setPassword] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!greeting && typeof window !== "undefined") router.replace("/home")
  }, [greeting, router])

  if (!greeting) return null

  const publicBase = process.env.NEXT_PUBLIC_PUBLIC_BASE_URL || "https://daragent.ru"

  const createShare = async () => {
    if (!greeting.projectId || !greeting.generationId) {
      setError("Сначала дождитесь готовности видео")
      return
    }
    setBusy(true)
    setError(null)
    try {
      // The password is sent in the JSON body, never in the URL.
      const delivery = await createDelivery(greeting.projectId, password || undefined)
      if (!delivery.public_url) throw new Error("Сервер не вернул ссылку доставки")
      const token = delivery.public_url.split("/")[2]
      if (password) await accessProtectedShare(token, password)
      updateCurrentGreeting({
        deliveryId: delivery.id,
        shareToken: token,
        shareUrl: `${publicBase}${delivery.public_url}`,
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось создать ссылку")
    } finally {
      setBusy(false)
    }
  }

  const shareUrl = greeting.shareUrl || ""

  const copyLink = async () => {
    if (!shareUrl || typeof navigator === "undefined" || !navigator.clipboard) return
    await navigator.clipboard.writeText(shareUrl)
  }

  return (
    <div className="min-h-screen bg-background px-4 py-8">
      <div className="mx-auto max-w-2xl">
        <button onClick={() => router.back()} className="flex items-center text-sm text-muted-foreground hover:text-foreground mb-4">
          <ArrowLeft className="h-4 w-4 mr-1" />
          {t("greeting.share.back")}
        </button>
        <h1 className="text-2xl font-bold mb-2">{t("greeting.share.title")}</h1>
        <p className="text-muted-foreground mb-6">{t("greeting.share.subtitle")}</p>

        {!shareUrl && (
          <Card className="mb-6">
            <CardContent className="space-y-3 py-5">
              <label htmlFor="share-password" className="text-sm">
                Пароль ссылки (необязательно)
              </label>
              <input
                id="share-password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm"
                autoComplete="new-password"
              />
              <Button onClick={createShare} disabled={busy}>
                {busy ? "Создаём ссылку…" : "Создать ссылку для получателя"}
              </Button>
            </CardContent>
          </Card>
        )}

        {error && <p className="mb-4 text-sm text-destructive" role="alert">{error}</p>}

        {shareUrl && (
          <>
            <div className="grid grid-cols-3 gap-4">
              <Card className="cursor-pointer hover:border-primary/50" onClick={copyLink}>
                <CardContent className="py-8 flex flex-col items-center gap-3">
                  <Link2 className="h-8 w-8 text-primary" />
                  <span className="text-sm font-medium">{t("greeting.share.copy_link")}</span>
                </CardContent>
              </Card>
              <Card
                className="cursor-pointer hover:border-primary/50"
                onClick={() => window.open(`https://wa.me/?text=${encodeURIComponent(shareUrl)}`, "_blank")}
              >
                <CardContent className="py-8 flex flex-col items-center gap-3">
                  <MessageCircle className="h-8 w-8 text-green-500" />
                  <span className="text-sm font-medium">{t("greeting.share.whatsapp")}</span>
                </CardContent>
              </Card>
              <Card
                className="cursor-pointer hover:border-primary/50"
                onClick={() => window.open(`https://t.me/share/url?url=${encodeURIComponent(shareUrl)}`, "_blank")}
              >
                <CardContent className="py-8 flex flex-col items-center gap-3">
                  <Send className="h-8 w-8 text-blue-500" />
                  <span className="text-sm font-medium">{t("greeting.share.telegram")}</span>
                </CardContent>
              </Card>
            </div>

            <div className="mt-6 p-4 rounded-lg border bg-muted/50">
              <p className="text-xs text-muted-foreground mb-2">Ссылка на поздравление:</p>
              <p className="text-sm font-mono break-all">{shareUrl}</p>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
