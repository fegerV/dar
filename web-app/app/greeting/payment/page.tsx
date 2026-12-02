"use client"

import { useCallback, useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { useTranslation } from "react-i18next"
import { ArrowLeft, CreditCard, Coins } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card"
import { Progress } from "@/components/ui/progress"
import { useAppStore } from "@/store/app-store"
import { createPayment, getPayment, getProject, getWallet } from "@/lib/greeting-api"

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

export default function GreetingPaymentPage() {
  const { t } = useTranslation()
  const router = useRouter()
  const { state, updateCurrentGreeting } = useAppStore()
  const greeting = state.currentGreeting
  const [price, setPrice] = useState<number | null>(null)
  const [bonusAvailable, setBonusAvailable] = useState(0)
  const [processing, setProcessing] = useState(false)
  const [progress, setProgress] = useState(0)
  const [error, setError] = useState<string | null>(null)

  const projectId = greeting?.projectId
  const idempotencyKey = greeting?.idempotencyKey

  useEffect(() => {
    if (!projectId) {
      router.replace("/greeting/review")
      return
    }
    let cancelled = false
    ;(async () => {
      try {
        const [project, wallet] = await Promise.all([getProject(projectId), getWallet()])
        if (cancelled) return
        setPrice(Number(project.price_rub))
        setBonusAvailable(Number(wallet.bonus_balance))
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Не удалось загрузить оплату")
      }
    })()
    return () => { cancelled = true }
  }, [projectId, router])

  // Resume after returning from the YooKassa confirmation page or a reload.
  useEffect(() => {
    const paymentId = greeting?.paymentId
    if (!paymentId || greeting?.payment?.status === "completed") return
    let cancelled = false
    ;(async () => {
      for (let attempt = 0; attempt < 30 && !cancelled; attempt += 1) {
        try {
          const payment = await getPayment(paymentId)
          if (payment.status === "paid") {
            updateCurrentGreeting({
              payment: {
                amount: payment.amount_rub,
                currency: "RUB",
                method: "card",
                status: "completed",
                bonusUsed: payment.bonus_amount_rub,
              },
            })
            router.push("/greeting/generation")
            return
          }
          if (payment.status === "failed" || payment.status === "canceled") {
            setError("Платёж не прошёл. Попробуйте ещё раз.")
            setProcessing(false)
            return
          }
        } catch {
          // transient polling failure — keep waiting
        }
        await sleep(2000)
      }
    })()
    return () => { cancelled = true }
  }, [greeting?.paymentId, greeting?.payment?.status, router, updateCurrentGreeting])

  const handlePay = useCallback(async () => {
    if (!projectId || !idempotencyKey || price === null) return
    setProcessing(true)
    setError(null)
    setProgress(10)
    try {
      const payment = await createPayment(projectId, `${idempotencyKey}:payment`)
      updateCurrentGreeting({
        paymentId: payment.id,
        payment: {
          amount: payment.amount_rub,
          currency: "RUB",
          method: "card",
          status: "pending",
          bonusUsed: payment.bonus_amount_rub,
        },
      })
      setProgress(60)
      if (payment.confirmation_url) {
        // Redirect to the provider; on return the polling effect resumes.
        window.location.assign(payment.confirmation_url)
        return
      }
      if (payment.status === "paid") {
        updateCurrentGreeting({
          payment: {
            amount: payment.amount_rub,
            currency: "RUB",
            method: "card",
            status: "completed",
            bonusUsed: payment.bonus_amount_rub,
          },
        })
        setProgress(100)
        router.push("/greeting/generation")
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Ошибка оплаты")
      setProcessing(false)
    }
  }, [projectId, idempotencyKey, price, router, updateCurrentGreeting])

  if (!greeting || !projectId) return null

  const bonus = Math.min(bonusAvailable, price ?? 0)
  const total = Math.max(0, (price ?? 0) - bonus)

  return (
    <div className="min-h-screen bg-background px-4 py-8">
      <div className="mx-auto max-w-2xl">
        <button onClick={() => router.back()} className="flex items-center text-sm text-muted-foreground hover:text-foreground mb-4">
          <ArrowLeft className="h-4 w-4 mr-1" />
          {t("common.back")}
        </button>
        <h1 className="text-2xl font-bold mb-2">{t("greeting.payment.title")}</h1>
        <p className="text-muted-foreground mb-6">{t("greeting.payment.subtitle")}</p>

        <Card>
          <CardHeader><CardTitle>Заказ</CardTitle></CardHeader>
          <CardContent className="space-y-4">
            <div className="flex justify-between">
              <span>{t("greeting.payment.price")}</span>
              <span className="font-medium">{price ?? "…"} ₽</span>
            </div>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Coins className="h-4 w-4 text-yellow-500" />
                <span>{t("greeting.payment.bonus")} (доступно {bonusAvailable} ₽)</span>
              </div>
              <span className="text-sm text-muted-foreground">спишется автоматически</span>
            </div>
            <div className="border-t pt-3 flex justify-between text-lg font-semibold">
              <span>{t("greeting.payment.total")}</span>
              <span>{total} ₽</span>
            </div>
          </CardContent>
        </Card>

        {processing && (
          <div className="mt-6 space-y-2">
            <Progress value={progress} />
            <p className="text-sm text-muted-foreground text-center">Обработка платежа…</p>
          </div>
        )}
        {error && <p className="mt-4 text-sm text-destructive" role="alert">{error}</p>}

        <div className="flex gap-3 pt-6">
          <Button variant="outline" onClick={() => router.back()} disabled={processing} className="flex-1">
            {t("common.back")}
          </Button>
          <Button onClick={handlePay} disabled={processing || price === null} className="flex-1 flex items-center gap-2">
            <CreditCard className="h-4 w-4" />
            {processing ? `${progress}%` : t("greeting.payment.pay")}
          </Button>
        </div>
      </div>
    </div>
  )
}
