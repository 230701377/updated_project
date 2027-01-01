
import { NextRequest, NextResponse } from 'next/server';

export async function GET(request: NextRequest) {
  return proxyRequest(request, 'GET');
}

export async function POST(request: NextRequest) {
  return proxyRequest(request, 'POST');
}

export async function PUT(request: NextRequest) {
  return proxyRequest(request, 'PUT');
}

export async function PATCH(request: NextRequest) {
  return proxyRequest(request, 'PATCH');
}

export async function DELETE(request: NextRequest) {
  return proxyRequest(request, 'DELETE');
}

async function proxyRequest(request: NextRequest, method: string) {
  const backendUrl =
    process.env.INTERNAL_API_URL ||
    process.env.NEXT_PUBLIC_BACKEND_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    'http://backend:8000';

  const pathname = request.nextUrl.pathname;

  // Strip /api/proxy prefix
  const strippedPath = pathname.replace(/^\/api\/proxy/, '') || '';

  let backendPath: string;

  if (strippedPath === '' || strippedPath === '/') {
    backendPath = '/';
  } else if (strippedPath.startsWith('/health')) {
    backendPath = strippedPath;
  } else {
    backendPath = `/api/v1${strippedPath}`;
  }

  // Use the Docker service name when connecting from the frontend container.
  // Keep the query string (pagination, filters, search) on the upstream call.
  const targetUrl = `${backendUrl}${backendPath}${request.nextUrl.search || ""}`;

  // Forward the raw request body bytes. Reading multipart/form-data (PDF,
  // DOCX uploads) with request.text() UTF-8 decodes the binary payload and
  // corrupts it, so the backend receives an unreadable document. arrayBuffer
  // preserves the exact bytes; JSON bodies are unaffected.
  let body: BodyInit | undefined = undefined;

  if (['POST', 'PUT', 'PATCH'].includes(method)) {
    const buffer = await request.arrayBuffer();
    if (buffer.byteLength > 0) {
      body = new Uint8Array(buffer);
    }
  }

  const headers: Record<string, string> = {};

  request.headers.forEach((value, key) => {
    if (!['host', 'connection', 'content-length'].includes(key.toLowerCase())) {
      headers[key] = value;
    }
  });

  try {
    const fetchOptions: RequestInit = {
      method,
      headers,
      redirect: 'follow',
    };

    if (body !== undefined) {
      fetchOptions.body = body;
    }

    const response = await fetch(targetUrl, fetchOptions);

    const responseHeaders = new Headers();

    response.headers.forEach((value, key) => {
      if (!['transfer-encoding', 'content-length'].includes(key.toLowerCase())) {
        responseHeaders.append(key, value);
      }
    });

    return new NextResponse(response.body, {
      status: response.status,
      headers: responseHeaders,
    });
  } catch (error) {
    console.error('Proxy error:', error);

    return NextResponse.json(
      {
        detail: `Backend connection failed: ${
          error instanceof Error ? error.message : 'Unknown error'
        }`,
      },
      { status: 502 }
    );
  }
}
