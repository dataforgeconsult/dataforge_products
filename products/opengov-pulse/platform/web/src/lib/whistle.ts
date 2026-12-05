// End-to-end encryption for the whistleblower channel, entirely in the browser (WebCrypto).
//  - The workspace creates an RSA-OAEP-3072 key pair. The private key is wrapped with AES-GCM under a key derived from the
//    investigators' passphrase (PBKDF2-SHA256, 310k iterations) before it is stored. The server never sees the passphrase,
//    the private key or any report text.
//  - A reporter's browser encrypts the report with a fresh AES-256-GCM key, and wraps that key with the public key.

const enc = new TextEncoder();
const dec = new TextDecoder();
function b64(b: ArrayBuffer | Uint8Array) {
  const bytes = b instanceof Uint8Array ? b : new Uint8Array(b);
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
const unb64 = (s: string): Uint8Array<ArrayBuffer> => Uint8Array.from(atob(s), (c) => c.charCodeAt(0)) as Uint8Array<ArrayBuffer>;
const ITER = 310_000;

async function passKey(pass: string, salt: Uint8Array<ArrayBuffer>) {
  const base = await crypto.subtle.importKey("raw", enc.encode(pass), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey({ name: "PBKDF2", salt, iterations: ITER, hash: "SHA-256" }, base, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
}

export async function createChannelKey(passphrase: string) {
  const pair = await crypto.subtle.generateKey({ name: "RSA-OAEP", modulusLength: 3072, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["encrypt", "decrypt"]);
  const publicJwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
  const pkcs8 = await crypto.subtle.exportKey("pkcs8", pair.privateKey);
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await passKey(passphrase, salt), pkcs8);
  return { public_key: publicJwk, wrapped_private_key: { salt: b64(salt), iv: b64(iv), ct: b64(ct), iterations: ITER } };
}

export async function unlockChannelKey(wrapped: { salt: string; iv: string; ct: string }, passphrase: string): Promise<CryptoKey> {
  let pkcs8: ArrayBuffer;
  try {
    pkcs8 = await crypto.subtle.decrypt({ name: "AES-GCM", iv: unb64(wrapped.iv) }, await passKey(passphrase, unb64(wrapped.salt)), unb64(wrapped.ct));
  } catch {
    throw new Error("That passphrase is not correct");
  }
  return crypto.subtle.importKey("pkcs8", pkcs8, { name: "RSA-OAEP", hash: "SHA-256" }, false, ["decrypt"]);
}

export async function encryptReport(publicJwk: JsonWebKey, report: Record<string, unknown>) {
  const pub = await crypto.subtle.importKey("jwk", { ...publicJwk, alg: "RSA-OAEP-256" }, { name: "RSA-OAEP", hash: "SHA-256" }, false, ["encrypt"]);
  const aes = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, true, ["encrypt"]);
  const raw = await crypto.subtle.exportKey("raw", aes);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, aes, enc.encode(JSON.stringify(report)));
  const wrapped = await crypto.subtle.encrypt({ name: "RSA-OAEP" }, pub, raw);
  return { wrapped_key: b64(wrapped), iv: b64(iv), ciphertext: b64(ct) };
}

export async function decryptReport(priv: CryptoKey, env: { wrapped_key: string; iv: string; ciphertext: string }) {
  const raw = await crypto.subtle.decrypt({ name: "RSA-OAEP" }, priv, unb64(env.wrapped_key));
  const aes = await crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["decrypt"]);
  const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: unb64(env.iv) }, aes, unb64(env.ciphertext));
  return JSON.parse(dec.decode(pt));
}

export async function fileToBase64(f: File): Promise<{ name: string; type: string; data: string }> {
  return { name: f.name, type: f.type, data: b64(await f.arrayBuffer()) };
}
