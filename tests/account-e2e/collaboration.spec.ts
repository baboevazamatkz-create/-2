import { test, expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
const dlg = (page: Page) =>
  page.getByRole("dialog", { name: "Совместная работа" });
async function login(page: Page, who: "owner" | "member") {
  await page.goto("/");
  await page.getByLabel("Имя пользователя").fill(who + ".fixture");
  await page
    .getByLabel("Пароль")
    .fill("synthetic browser " + who + " fixture password");
  await page.getByRole("button", { name: "Войти", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Совместная работа" }),
  ).toBeVisible();
}
async function setup(page: Page) {
  return page.evaluate(async () => {
    const headers = {
      Authorization: "Bearer " + sessionStorage.getItem("stroysvod.account.v1"),
      "Content-Type": "application/json",
    };
    async function req(path: string, method = "GET", data?: unknown) {
      const res = await fetch("/api" + path, {
        method,
        headers:
          data instanceof FormData
            ? { Authorization: headers.Authorization }
            : headers,
        body: data instanceof FormData ? data : JSON.stringify(data),
      });
      if (!res.ok) throw new Error("Fixture setup failed: " + res.status);
      return res.json();
    }
    const org = await req("/organizations", "POST", {
      name: "Фиктивный Макет",
    });
    const p = (
      await req("/projects?own=company", "POST", {
        project: { name: "Синтетический объект" },
        blocks: [
          {
            id: "company",
            type: "organization",
            kind: "Генподрядчик",
            name: "Фиктивный Макет",
          },
          { id: "site", type: "object", name: "Макет" },
        ],
      })
    ).project;
    const base = "/p/" + p.id;
    await req(base + "/organization-bindings/company", "POST", {
      organization: org.id,
      role: "Генподрядчик",
      version: p.version,
    });
    const form = new FormData();
    form.append(
      "file",
      new Blob(["OPEN-ALPHA\nPRIVATE-BETA\nOPEN-GAMMA"], {
        type: "text/plain",
      }),
      "fixture.txt",
    );
    const docId = (
      await req(base + "/upload?scope=project&block=site", "POST", form)
    ).uploaded;
    const doc = await req(base + "/docs/" + docId);
    await req(base + "/docs/" + docId + "/review", "POST", {
      kind: "record",
      scope: "project",
      status: "confirmed",
      version: doc.revision,
      facts: doc.facts.map(
        (f: { key: string; ref: string; value: string }) => ({
          key: f.key,
          ref: f.ref,
          value: f.value,
          state: "confirmed",
        }),
      ),
    });
    await req(base + "/activate", "POST");
    return { pid: p.id, doc: docId };
  });
}

test("Только выбранные строки: два аккаунта, оригинал отдельно, отзыв", async ({
  browser,
}) => {
  const ownerCtx = await browser.newContext(),
    memberCtx = await browser.newContext();
  try {
    const owner = await ownerCtx.newPage(),
      member = await memberCtx.newPage();
    await login(owner, "owner");
    const { pid, doc } = await setup(owner);
    await owner.reload();
    await login(member, "member");
    await member.getByRole("button", { name: "Совместная работа" }).click();
    const m = dlg(member);
    await m
      .getByRole("button", { name: "Входящие и доступные проекты" })
      .click();
    await m.getByRole("button", { name: "Создать одноразовый код" }).click();
    await expect(m.getByLabel("Код для ручной передачи")).toBeVisible();
    const code = await m.getByLabel("Код для ручной передачи").inputValue();
    await owner.getByRole("button", { name: "Совместная работа" }).click();
    const o = dlg(owner);
    await o
      .getByLabel("Связанная карточка организации")
      .selectOption("company");
    await o.getByLabel("Одноразовый код участника").fill(code);
    await o.getByRole("button", { name: "Создать приглашение" }).click();
    await expect(
      o.getByText("Ожидает принятия", { exact: false }),
    ).toBeVisible();
    await m
      .getByRole("button", { name: "Обновить приглашения и доступы" })
      .click();
    await m.getByRole("button", { name: "Принять приглашение" }).click();
    await expect(m.getByText("Приглашение принято.")).toBeVisible();
    await o
      .getByRole("button", { name: "Обновить участников и доступы" })
      .click();
    await o
      .getByLabel("Принявший приглашение участник")
      .selectOption({ label: "member.fixture · Фиктивный Макет" });
    await o.getByLabel("Подтверждённый локальный документ").selectOption(doc);
    const selected = o.getByRole("checkbox", { name: /OPEN-ALPHA/ }),
      original = o.getByRole("checkbox", { name: /Дополнительно разрешаю/ });
    await expect(selected).not.toBeChecked();
    await expect(original).not.toBeChecked();
    await expect(
      o.getByRole("button", { name: "Предоставить выбранный доступ" }),
    ).toBeDisabled();
    await selected.check();
    await o
      .getByRole("button", { name: "Предоставить выбранный доступ" })
      .click();
    await expect(
      o.getByText("Выбранные строки открыты участнику."),
    ).toBeVisible();
    await m
      .getByRole("button", { name: "Обновить приглашения и доступы" })
      .click();
    await m.getByLabel("Приглашённый проект").selectOption(pid);
    await m.getByRole("button", { name: "Прочитать открытые строки" }).click();
    await expect(m.getByText("OPEN-ALPHA", { exact: true })).toBeVisible();
    await expect(m.getByText("PRIVATE-BETA", { exact: true })).toHaveCount(0);
    await expect(
      m.getByRole("button", { name: "Скачать весь оригинал" }),
    ).toHaveCount(0);
    await m.getByLabel("Поиск по открытым строкам").fill("PRIVATE-BETA");
    await m.getByRole("button", { name: "Найти", exact: true }).click();
    await expect(
      m.getByText("В открытых строках совпадений нет."),
    ).toBeVisible();
    expect(
      await member.evaluate(
        async ({ pid, doc }) =>
          (
            await fetch("/api/p/" + pid + "/docs/" + doc + "/file", {
              headers: {
                Authorization:
                  "Bearer " + sessionStorage.getItem("stroysvod.account.v1"),
              },
            })
          ).status,
        { pid, doc },
      ),
    ).toBe(404);
    await o
      .getByRole("button", { name: "Отозвать источник", exact: true })
      .click();
    await o
      .getByRole("button", { name: "Подтвердить отзыв источника" })
      .click();
    await expect(o.getByText("Доступ к источнику отозван.")).toBeVisible();
    await m.getByRole("button", { name: "Прочитать открытые строки" }).click();
    await expect(m.getByRole("alert")).toContainText("Источник недоступен");
    await expect(m.getByText("OPEN-ALPHA", { exact: true })).toHaveCount(0);
    await m
      .getByRole("button", { name: "Перечитать доступные источники" })
      .click();
    await expect(
      m.getByText("Нет отдельно открытых источников."),
    ).toBeVisible();
    // New explicit, full-original grant; default checkbox reset and actual download.
    await o.getByLabel("Подтверждённый локальный документ").selectOption(doc);
    await expect(original).not.toBeChecked();
    await selected.check();
    await original.check();
    await o
      .getByRole("button", { name: "Предоставить выбранный доступ" })
      .click();
    await expect(
      o.getByText(/Действует · 1 строк · Весь оригинал разрешён/),
    ).toBeVisible();
    await m
      .getByRole("button", { name: "Перечитать доступные источники" })
      .click();
    const downloading = member.waitForEvent("download");
    await m.getByRole("button", { name: "Скачать весь оригинал" }).click();
    const downloaded = await downloading;
    expect(downloaded.suggestedFilename()).toBe("fixture.txt");
    expect(readFileSync((await downloaded.path())!).toString()).toBe("OPEN-ALPHA\nPRIVATE-BETA\nOPEN-GAMMA");
    await o.getByRole("button", { name: "Отозвать участника" }).click();
    await o
      .getByRole("button", { name: "Подтвердить отзыв участника" })
      .click();
    await expect(o.getByText("Доступ участника отозван.")).toBeVisible();
    await m
      .getByRole("button", { name: "Обновить приглашения и доступы" })
      .click();
    await expect(
      m.getByLabel("Приглашённый проект").locator("option"),
    ).toHaveCount(1);
  } finally {
    await ownerCtx.close();
    await memberCtx.close();
  }
});
