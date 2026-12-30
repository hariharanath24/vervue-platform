module.exports = (_request, response) => {
  response.setHeader("Cache-Control", "no-store");
  response.setHeader("Content-Type", "application/javascript; charset=utf-8");

  const configuredUrl = (process.env.VERVUE_API_BASE_URL || "").trim();

  // Default to same-origin when FastAPI is deployed on the same Vercel project.
  if (!configuredUrl) {
    response.status(200).send('window.VERVUE_API_BASE_URL = "";');
    return;
  }

  let apiUrl;
  try {
    apiUrl = new URL(configuredUrl);
  } catch {
    response.status(200).send(
      'window.VERVUE_API_CONFIG_ERROR = "The production API URL is invalid.";'
    );
    return;
  }

  if (apiUrl.protocol !== "https:") {
    response.status(200).send(
      'window.VERVUE_API_CONFIG_ERROR = "The production API URL must use HTTPS.";'
    );
    return;
  }

  if (apiUrl.pathname !== "/" || apiUrl.search || apiUrl.hash) {
    response.status(200).send(
      'window.VERVUE_API_CONFIG_ERROR = "The production API URL must be an HTTPS origin without a path.";'
    );
    return;
  }

  response.status(200).send(
    `window.VERVUE_API_BASE_URL = ${JSON.stringify(apiUrl.origin)};`
  );
};
