// window.ethereum (MetaMask) helpers for token-based sign-in: request accounts,
// then personal_sign the server-provided challenge message.
export function hasMetaMask() {
  return typeof window !== "undefined" && !!window.ethereum;
}

export async function requestAccounts() {
  if (!hasMetaMask()) throw new Error("MetaMask is not installed.");
  const accounts = await window.ethereum.request({ method: "eth_requestAccounts" });
  if (!accounts || !accounts.length) throw new Error("No MetaMask account available.");
  return accounts[0];
}

export async function personalSign(address, message) {
  return window.ethereum.request({ method: "personal_sign", params: [message, address] });
}
