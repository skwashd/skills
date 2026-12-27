import { request } from "./http.js";

export async function createRefund({ chargeId, amountCents }) {
  const response = await request("POST", "/v2/refunds", { charge: chargeId, amount: amountCents });
  const body = await response.json();
  if (!response.ok || body.status !== "succeeded") {
    throw new Error(`refund failed: ${body.status ?? response.status}`);
  }
  return body;
}
