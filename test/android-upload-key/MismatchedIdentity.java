// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Frank Secilia

import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;

/** Build a PKCS#12 fixture with a valid certificate but an unrelated RSA private key. */
class MismatchedIdentity {
    private static KeyStore load(String path, char[] password) throws Exception {
        KeyStore store = KeyStore.getInstance("PKCS12");
        try (var input = Files.newInputStream(Path.of(path))) {
            store.load(input, password);
        }
        return store;
    }

    public static void main(String[] args) throws Exception {
        char[] password = System.getenv("BRIDGE_ANDROID_SIGNING_PASSWORD").toCharArray();
        KeyStore original = load(args[0], password);
        KeyStore other = load(args[1], password);
        original.setKeyEntry("upload", other.getKey("upload", password), password, original.getCertificateChain("upload"));
        try (var output = Files.newOutputStream(Path.of(args[0]))) {
            original.store(output, password);
        }
    }
}
