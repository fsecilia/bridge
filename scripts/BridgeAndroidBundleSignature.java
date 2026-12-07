// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Frank Secilia

import java.io.OutputStream;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.cert.X509Certificate;
import java.util.Base64;
import java.util.HashSet;
import java.util.Set;
import java.util.jar.JarFile;
import java.util.jar.Manifest;

/** Verify every payload entry against the authorized upload certificate, without public CA trust. */
class BridgeAndroidBundleSignature {
    private static final Set<String> SIGNATURE_FILES = Set.of(
        "META-INF/MANIFEST.MF", "META-INF/UPLOAD.SF", "META-INF/UPLOAD.RSA");

    public static void main(String[] args) {
        try {
            verify(args);
        } catch (Exception error) {
            System.err.println("Bundle signature verification failed: " + error);
            System.exit(1);
        }
    }

    private static void verify(String[] args) throws Exception {
        if (args.length != 2) {
            throw new IllegalArgumentException("expected bundle path and authorized SHA-256 fingerprint");
        }
        int count = 0;
        try (JarFile bundle = new JarFile(Path.of(args[0]).toFile(), true)) {
            // Require the complete manifest digest, not merely the per-section fallback permitted by JAR signing.
            // Otherwise deleting an entry and its manifest section could leave all remaining entries valid.
            var manifest = bundle.getManifest();
            byte[] manifestBytes;
            try (var input = bundle.getInputStream(bundle.getJarEntry("META-INF/MANIFEST.MF"))) {
                manifestBytes = input.readAllBytes();
            }
            Manifest signature;
            try (var input = bundle.getInputStream(bundle.getJarEntry("META-INF/UPLOAD.SF"))) {
                signature = new Manifest(input);
            }
            String manifestHash = Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-256").digest(manifestBytes));
            if (!manifestHash.equals(signature.getMainAttributes().getValue("SHA-256-Digest-Manifest"))) {
                throw new SecurityException("complete signed manifest digest mismatch");
            }
            Set<String> payload = new HashSet<>();
            var entries = bundle.entries();
            while (entries.hasMoreElements()) {
                var entry = entries.nextElement();
                if (entry.isDirectory() || SIGNATURE_FILES.contains(entry.getName())) {
                    continue;
                }
                // JarFile authenticates the entry only after its entire contents have been read.
                try (var input = bundle.getInputStream(entry)) {
                    input.transferTo(OutputStream.nullOutputStream());
                }
                var signers = entry.getCodeSigners();
                if (signers == null || signers.length != 1) {
                    throw new SecurityException("expected exactly one signer for " + entry.getName());
                }
                var certificate = (X509Certificate) signers[0].getSignerCertPath().getCertificates().get(0);
                certificate.checkValidity();
                byte[] hash = MessageDigest.getInstance("SHA-256").digest(certificate.getEncoded());
                StringBuilder fingerprint = new StringBuilder();
                for (byte value : hash) {
                    fingerprint.append(String.format("%02X", value & 0xff));
                }
                if (!fingerprint.toString().equals(args[1])) {
                    throw new SecurityException("unauthorized signer for " + entry.getName() + ": " + fingerprint);
                }
                payload.add(entry.getName());
                ++count;
            }
            if (!payload.equals(manifest.getEntries().keySet())) {
                throw new SecurityException("signed manifest and payload inventory differ");
            }
        }
        if (count == 0) {
            throw new SecurityException("bundle contains no signed payload");
        }
        System.out.println("Verified " + count + " payload entries against SHA-256 " + args[1]);
    }
}
