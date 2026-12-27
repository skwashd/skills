import { request } from "./http.js";

export async function createCharge({ amountCents, currency, token }) {
  const response = await request("POST", "/v2/charges", { amount: amountCents, currency, source: token });
  const body = await response.json();
  if (!response.ok || body.status !== "succeeded") {
    throw new Error(`charge failed: ${body.status ?? response.status}`);
  }
  return body;
}
