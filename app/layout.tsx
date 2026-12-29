import type { Metadata } from "next";
import "./globals.css";
import VersionBanner from "@/components/VersionBanner";
import PushSetup from "@/components/PushSetup";
import LoginButton from "@/components/LoginButton";
import ThemeToggle from "@/components/ThemeToggle";
import CalculadoraPlazosButton from "@/components/CalculadoraPlazosButton";
import { AuthProvider } from "@/lib/auth";
import { ThemeProvider } from "@/lib/theme";

export const metadata: Metadata = {
  title: "UEEDA Pedidos de acceso a la información pública",
  description: "Panel de registro y seguimiento de pedidos de acceso a la información pública",
  manifest: "/manifest.json",
  icons: {
    icon: [
      { url: "/icon-192.png", sizes: "192x192", type: "image/png" },
      { url: "/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
    apple: "/icon-192.png",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="es">
      <body className="min-h-screen antialiased">
        <ThemeProvider>
          <AuthProvider>
            <VersionBanner />
            <PushSetup />
            <LoginButton />
            <CalculadoraPlazosButton />
            <ThemeToggle />
            {/* Los botones flotantes (fijos a la derecha, ~68px de ancho) tapaban
                el contenido en ventanas angostas (ej. con un panel lateral
                abierto): se reserva ese margen hasta pantallas xl. */}
            <div className="pr-[4.5rem] xl:pr-0">{children}</div>
          </AuthProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
