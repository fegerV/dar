package com.daragent.payment

import com.daragent.data.network.api.PaymentsApi
import com.daragent.data.network.dto.ConsumeEntitlementRequest
import com.daragent.data.network.dto.EntitlementResponse
import com.daragent.data.network.dto.PaymentCreateRequest
import com.daragent.data.network.dto.PaymentResponse
import com.daragent.data.network.dto.WalletResponse
import com.daragent.data.repository.PaymentRepositoryImpl
import kotlinx.coroutines.test.runTest
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import retrofit2.Response

/**
 * Exercises the real [PaymentRepositoryImpl] against a fake [PaymentsApi].
 * A plain fake avoids the known problem of stubbing Kotlin suspend functions
 * with Mockito argument matchers.
 */
class PaymentRepositoryTest {

    private lateinit var api: FakePaymentsApi
    private lateinit var repository: PaymentRepositoryImpl

    @Before
    fun setup() {
        api = FakePaymentsApi()
        repository = PaymentRepositoryImpl(api)
    }

    @Test
    fun `createPayment returns success when API call succeeds`() = runTest {
        val result = repository.createPayment("project-1", "yookassa")

        assertTrue(result.isSuccess)
        assertEquals("pay_123", result.getOrNull()?.id)
        assertEquals("https://yookassa.ru/pay/123", result.getOrNull()?.confirmationUrl)
    }

    @Test
    fun `createPayment returns failure when API call fails`() = runTest {
        api.createResponse = Response.error(500, "Error".toResponseBody(null))

        val result = repository.createPayment("project-1", "yookassa")

        assertTrue(result.isFailure)
    }

    @Test
    fun `getPaymentStatus returns payment when API call succeeds`() = runTest {
        api.payment = paymentResponse(status = "succeeded")

        val result = repository.getPaymentStatus("pay_123")

        assertTrue(result.isSuccess)
        assertEquals("pay_123", result.getOrNull()?.id)
        assertEquals("succeeded", result.getOrNull()?.status)
    }

    @Test
    fun `wallet returns balance from backend`() = runTest {
        api.wallet = WalletResponse(
            user_id = "user-1",
            balance_rub = 100.0,
            bonus_balance = 50.0,
            updated_at = "2026-12-03T00:00:00Z",
        )

        val result = repository.wallet()

        assertTrue(result.isSuccess)
        assertEquals(100.0, result.getOrNull()?.balanceRub)
        assertEquals(50.0, result.getOrNull()?.bonusBalance)
    }

    private fun paymentResponse(status: String) = PaymentResponse(
        id = "pay_123",
        project_id = "project-1",
        status = status,
        method = "yookassa",
        amount_rub = 499.0,
        bonus_amount_rub = 0.0,
        discount_rub = 0.0,
        confirmation_url = "https://yookassa.ru/pay/123",
        created_at = "2026-12-03T00:00:00Z",
    )
}

private class FakePaymentsApi : PaymentsApi {
    var createResponse: Response<PaymentResponse> =
        Response.success(
            PaymentResponse(
                id = "pay_123",
                project_id = "project-1",
                status = "pending",
                method = "yookassa",
                amount_rub = 499.0,
                bonus_amount_rub = 0.0,
                discount_rub = 0.0,
                confirmation_url = "https://yookassa.ru/pay/123",
                created_at = "2026-12-03T00:00:00Z",
            )
        )
    var payment: PaymentResponse? = null
    var wallet: WalletResponse? = null

    override suspend fun create(
        projectId: String,
        request: PaymentCreateRequest,
    ): Response<PaymentResponse> = createResponse

    override suspend fun get(paymentId: String): Response<PaymentResponse> =
        payment?.let { Response.success(it) }
            ?: Response.error(404, "not found".toResponseBody(null))

    override suspend fun wallet(): Response<WalletResponse> =
        wallet?.let { Response.success(it) }
            ?: Response.error(404, "not found".toResponseBody(null))

    override suspend fun entitlements(): Response<List<EntitlementResponse>> =
        Response.success(emptyList())

    override suspend fun consumeEntitlement(
        entitlementId: String,
        request: ConsumeEntitlementRequest,
    ): Response<EntitlementResponse> = Response.error(404, "not found".toResponseBody(null))
}
