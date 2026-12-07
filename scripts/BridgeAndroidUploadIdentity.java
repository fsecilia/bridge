// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Frank Secilia

import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.Signature;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.security.interfaces.RSAPublicKey;
import java.util.Arrays;

/** Inspect an upload identity and prove possession of the certificate's private key. */
class BridgeAndroidUploadIdentity {
    public static void main(String[] args) {
        try {
            inspect(args);
        } catch (Exception error) {
            System.err.println("Upload identity verification failed: " + error);
            System.exit(1);
        }
    }

    private static void inspect(String[] args) throws Exception {
        if (args.length != 3 && args.length != 4) {
            throw new IllegalArgumentException("expected keystore, alias, certificate, and optional SHA-256 fingerprint");
        }
        char[] password = System.getenv("BRIDGE_ANDROID_KEYTOOL_PASSWORD").toCharArray();
        KeyStore store = KeyStore.getInstance("PKCS12");
        KeyStore.PrivateKeyEntry entry;
        try {
            try (InputStream input = Files.newInputStream(Path.of(args[0]))) {
                store.load(input, password);
            }
            if (!store.entryInstanceOf(args[1], KeyStore.PrivateKeyEntry.class)) {
                throw new IllegalArgumentException("alias '" + args[1] + "' is not a private-key entry");
            }
            entry = (KeyStore.PrivateKeyEntry) store.getEntry(args[1], new KeyStore.PasswordProtection(password));
        } finally {
            Arrays.fill(password, '\0');
        }
        X509Certificate certificate = (X509Certificate) entry.getCertificate();
        certificate.checkValidity();
        if (!(certificate.getPublicKey() instanceof RSAPublicKey) ||
            ((RSAPublicKey) certificate.getPublicKey()).getModulus().bitLength() != 3072 ||
            !certificate.getSigAlgName().equalsIgnoreCase("SHA256withRSA")) {
            throw new IllegalArgumentException("expected a 3072-bit RSA certificate signed with SHA-256");
        }
        try (InputStream input = Files.newInputStream(Path.of(args[2]))) {
            var exported = CertificateFactory.getInstance("X.509").generateCertificates(input);
            if (exported.size() != 1 || !certificate.equals(exported.iterator().next())) {
                throw new IllegalArgumentException("exported certificate does not match the keystore certificate");
            }
        }

        byte[] challenge = new byte[32];
        new SecureRandom().nextBytes(challenge);
        Signature signature = Signature.getInstance("SHA256withRSA");
        signature.initSign(entry.getPrivateKey());
        signature.update(challenge);
        byte[] proof = signature.sign();
        signature.initVerify(certificate);
        signature.update(challenge);
        if (!signature.verify(proof)) {
            throw new IllegalArgumentException("private key does not match the certificate");
        }

        byte[] digest = MessageDigest.getInstance("SHA-256").digest(certificate.getEncoded());
        StringBuilder fingerprint = new StringBuilder();
        for (byte value : digest) {
            fingerprint.append(String.format("%02X", value & 0xff));
        }
        if (args.length == 4 && !fingerprint.toString().equals(args[3])) {
            throw new IllegalArgumentException("unauthorized upload certificate: expected SHA-256 " + args[3] +
                ", found " + fingerprint);
        }
        System.out.println("SHA-256 fingerprint: " + fingerprint);
        System.out.println("Certificate expires: " + certificate.getNotAfter().toInstant());
    }
}
