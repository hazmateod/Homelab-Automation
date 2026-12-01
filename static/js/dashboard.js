document.addEventListener("DOMContentLoaded", () => {

    console.log("HIMP dashboard loaded.");

    initializePluginButtons();
    initializeRestartButton();
    initializeUpdateButtons();
    refreshMaintenanceReadiness();

});

function initializePluginButtons() {

    const buttons = document.querySelectorAll(".run-plugin");

    console.log(`Found ${buttons.length} Run buttons.`);

    buttons.forEach(button => {

        button.addEventListener("click", async () => {

            const plugin = button.dataset.plugin;

            const status = document.getElementById(`status-${plugin}`);
            const elapsed = document.getElementById(`elapsed-${plugin}`);

            button.disabled = true;
            button.textContent = "Running...";

            if (status) {
                status.textContent = "Running...";
                status.className = "badge bg-warning text-dark";
            }

            if (elapsed) {
                elapsed.textContent = "--";
            }

            try {

                const response = await fetch(`/api/plugins/${plugin}/run`, {
                    method: "POST"
                });

                const result = await response.json();

                if (result.success) {

                    button.textContent = "Completed";
                    button.classList.remove("btn-primary", "btn-danger");
                    button.classList.add("btn-success");

                    if (status) {
                        status.textContent = "Success";
                        status.className = "badge bg-success";
                    }

                } else {

                    button.textContent = "Failed";
                    button.classList.remove("btn-primary", "btn-success");
                    button.classList.add("btn-danger");

                    if (status) {
                        status.textContent = "Failed";
                        status.className = "badge bg-danger";
                    }

                }

                if (elapsed && result.elapsed !== undefined) {
                    elapsed.textContent = `${result.elapsed.toFixed(3)} sec`;
                }

            } catch (error) {

                console.error(error);

                button.textContent = "Error";
                button.classList.remove("btn-primary", "btn-success");
                button.classList.add("btn-danger");

                if (status) {
                    status.textContent = "Error";
                    status.className = "badge bg-danger";
                }

                if (elapsed) {
                    elapsed.textContent = "--";
                }

            }

        });

    });

}

function initializeRestartButton() {

    const restartButton = document.getElementById("restart-himp");

    if (!restartButton) {
        console.log("Restart button not found.");
        return;
    }

    console.log("Restart button initialized.");

    restartButton.addEventListener("click", async () => {

        const confirmed = confirm(
            "Restart the HIMP service?\n\nThe dashboard will be unavailable for a few seconds."
        );

        if (!confirmed) {
            return;
        }

        restartButton.disabled = true;
        restartButton.textContent = "Restarting...";

        try {

            const response = await fetch("/system/restart", {
                method: "POST"
            });

            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }

            console.log("Restart requested.");

            restartButton.classList.remove("btn-warning");
            restartButton.classList.add("btn-success");
            restartButton.textContent = "Restart Requested";

            setTimeout(() => {
                window.location.reload();
            }, 8000);

        } catch (error) {

            console.error(error);

            restartButton.disabled = false;
            restartButton.classList.remove("btn-success");
            restartButton.classList.add("btn-warning");
            restartButton.textContent = "Restart HIMP";

            alert("Unable to restart the HIMP service.");

        }

    });

}


const updateBlockerMessages = {
    prior_mutation_unverified: "A prior maintenance run needs reconciliation.",
    endpoint_review_required: "The inventory endpoint needs review.",
    maintenance_readiness_pending: "Verify the Ansible connection in Edit Host.",
    inventory_busy_after_dispatch: "Inventory became busy during this update.",
    target_plan_changed: "The inventory changed before dispatch.",
    run_timeout: "The update timed out before this host started.",
};

function inventoryRequestError(payload, status) {
    return payload.detail?.error ||
        (typeof payload.detail === "string" ? payload.detail : `Request failed (HTTP ${status}).`);
}

async function refreshMaintenanceReadiness() {
    const containers = document.querySelectorAll(".maintenance-readiness");
    if (!containers.length) return;

    try {
        const response = await fetch("/api/inventory/maintenance-readiness");
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const hosts = new Map(Object.entries(await response.json()));
        for (const container of containers) {
            renderMaintenanceReadiness(container, hosts.get(container.dataset.hostname));
        }
    } catch (error) {
        for (const container of containers) {
            container.textContent = `Maintenance readiness unavailable (${error.message}).`;
        }
    }
}

function renderMaintenanceReadiness(container, readiness) {
    const hostname = container.dataset.hostname;
    const updateButton = container.parentElement.querySelector(".update-target");
    container.replaceChildren();
    if (!readiness) {
        updateButton.disabled = updateButton.dataset.updating === "true";
        return;
    }
    updateButton.disabled = true;
    const list = document.createElement("ul");
    list.className = "mt-1 mb-1 ps-3";
    container.append(list);
    const row = (message) => {
        const item = document.createElement("li");
        item.textContent = message;
        list.append(item);
        return item;
    };
    const identity = {
        host_id: readiness.host_id,
        expected_incarnation: readiness.incarnation,
        expected_ip: readiness.ip,
        expected_user: readiness.user,
    };
    const status = document.createElement("p");
    status.className = "mb-1";
    status.setAttribute("role", "status");
    container.append(status);

    function action(item, label, path, payload) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "btn btn-sm btn-outline-light ms-1";
        button.textContent = label;
        item.append(" ", button);
        button.addEventListener("click", async () => {
            const body = payload();
            if (!body) return;
            button.disabled = true;
            status.textContent = "Saving verification…";
            try {
                const response = await fetch(`/api/inventory/hosts/${encodeURIComponent(hostname)}/${path}`, {
                    method: "POST",
                    headers: {"Content-Type": "application/json"},
                    body: JSON.stringify({...identity, ...body}),
                });
                const result = await response.json();
                if (!response.ok) throw new Error(inventoryRequestError(result, response.status));
                await refreshMaintenanceReadiness();
            } catch (error) {
                status.textContent = error.message;
                button.disabled = false;
            }
        });
    }

    if (readiness.readiness_pending) {
        row("Connection not verified. Open Edit and choose Verify and Save Changes.");
    }
    if (readiness.endpoint_review) {
        const item = row(`Review the endpoint ${readiness.user}@${readiness.ip}.`);
        for (const change of readiness.endpoint_changes || []) {
            const field = change.field === "ip" ? "Address" : "SSH user";
            const current = change.field === "ip" ? readiness.ip : readiness.user;
            if (change.new_value === current) {
                const detail = document.createElement("div");
                detail.textContent = `Last recorded ${field} change: ${change.old_value ?? "unset"} → ${current}`;
                item.append(detail);
            }
        }
        if (!readiness.readiness_pending) {
            action(item, "Confirm same host", "verified-move", () => {
                if (!window.confirm(
                    `Confirm that ${readiness.user}@${readiness.ip} is the same installation as ${hostname} and you verified access.`
                )) return null;
                return {
                    continuity_verified: true,
                };
            });
        }
    }
    for (const outcome of readiness.outcomes) {
        const item = row(`Prior maintenance ${outcome.status} for ${outcome.host}.`);
        const link = document.createElement("a");
        link.href = `/api/automation/maintenance-plans/${encodeURIComponent(outcome.plan_id)}/outcomes`;
        link.textContent = "View outcome";
        item.append(" ", link);
        action(item, "Reconcile", "reconcile-maintenance", () => {
            if (!window.confirm(
                `Confirm that the maintenance worker and remote operation have stopped and you verified the state of ${hostname} (${readiness.ip}).`
            )) return null;
            const note = window.prompt("Enter the host-state verification note.")?.trim();
            if (!note) return null;
            return {plan_id: outcome.plan_id, plan_host: outcome.host, note, confirm_drained: true};
        });
    }
}

function initializeUpdateButtons() {

    const buttons = document.querySelectorAll(".update-target");

    console.log(`Found ${buttons.length} Update buttons.`);

    buttons.forEach(button => {

        button.addEventListener("click", async () => {

            const type = button.dataset.updateType;
            const target = button.dataset.target;

            const confirmed = confirm(
                `Update ${type} "${target}"?\n\nThis will update the selected host or group using the HIMP update playbook.`
            );

            if (!confirmed) {
                return;
            }

            const originalText = button.textContent;
            const feedback = button.parentElement.querySelector(".update-feedback") || document.createElement("div");
            feedback.className = "update-feedback small mt-1";
            feedback.setAttribute("role", "status");
            feedback.replaceChildren();
            button.after(feedback);
            let executionId;

            button.disabled = true;
            button.dataset.updating = "true";
            button.textContent = "Updating...";
            button.classList.remove("btn-primary", "btn-success", "btn-danger");
            button.classList.add("btn-warning", "text-dark");

            try {

                const response = await fetch(
                    `/api/update/${type}/${encodeURIComponent(target)}`,
                    {
                        method: "POST"
                    }
                );

                const result = await response.json();
                if (!response.ok) throw new Error(inventoryRequestError(result, response.status));

                executionId = result.id;
                const operation = result.result ?? result;
                if (!operation.success && !operation.skipped) {
                    const reasons = Object.entries(operation.host_results || {})
                        .filter(([, outcome]) => outcome.reason)
                        .map(([name, outcome]) => `${name}: ${updateBlockerMessages[outcome.reason] || outcome.reason}`);
                    const log = [operation.stderr, operation.stdout].filter(Boolean).join("\n");
                    const failure = log.split("\n").find(line => /fatal:|\[ERROR\]|UNREACHABLE/i.test(line));
                    throw new Error(reasons.join(" ") || operation.error || failure || log.slice(0, 500) || "Maintenance failed.");
                }
                if (operation.skipped) {
                    button.disabled = false;
                    delete button.dataset.updating;
                    button.textContent = originalText;
                    button.classList.remove("btn-warning", "text-dark");
                    button.classList.add("btn-primary");
                    feedback.textContent = operation.stdout || "No eligible hosts. No update ran.";
                    return;
                }

                button.classList.remove("btn-warning", "text-dark");
                button.classList.add("btn-success");
                button.textContent = "Updated";

                setTimeout(() => {
                    window.location.reload();
                }, 1500);

            } catch (error) {

                feedback.textContent = error.message;
                if (Number.isInteger(executionId)) {
                    const link = document.createElement("a");
                    link.href = `/automation/executions/${executionId}`;
                    link.textContent = `View execution #${executionId}`;
                    feedback.append(" ", link);
                }

                button.disabled = false;
                delete button.dataset.updating;
                button.classList.remove("btn-warning", "text-dark");
                button.classList.add("btn-danger");
                button.textContent = "Failed";

                setTimeout(() => {
                    button.classList.remove("btn-danger");
                    button.classList.add("btn-primary");
                    button.textContent = originalText;
                }, 3000);

            }

        });

    });

}

/*
 * HIMP Inventory SSH Setup UI
 *
 * Supports:
 *   1. Existing / legacy administrative accounts.
 *   2. Dedicated himp-automation onboarding.
 *
 * HIMP executes SSH as the himp service identity using:
 *   /var/lib/himp/.ssh/id_ed25519
 */

document.addEventListener("DOMContentLoaded", () => {
    const modal = document.getElementById(
        "sshSetupModal"
    );

    if (!modal) {
        return;
    }

    const host = document.getElementById(
        "sshSetupHost"
    );

    const status = document.getElementById(
        "sshSetupCopyStatus"
    );

    const existingMode = document.getElementById(
        "sshSetupModeExisting"
    );

    const dedicatedMode = document.getElementById(
        "sshSetupModeDedicated"
    );

    const existingPanel = document.getElementById(
        "sshSetupExistingPanel"
    );

    const dedicatedPanel = document.getElementById(
        "sshSetupDedicatedPanel"
    );

    const finalUser = document.getElementById(
        "sshSetupFinalUser"
    );

    const finalBecome = document.getElementById(
        "sshSetupFinalBecome"
    );

    const existingBecomeStep = document.getElementById(
        "sshExistingBecomeStep"
    );

    let currentSource = "add";

    let currentValues = {
        hostname: "",
        ip: "",
        user: "",
        become: false,
    };

    function clearStatus() {
        status.textContent = "";
        status.classList.add("d-none");
    }

    function showStatus(message) {
        status.textContent = message;
        status.classList.remove("d-none");
    }

    function setCommand(id, value) {
        const element = document.getElementById(id);

        if (element) {
            element.value = value;
        }
    }

    function quoteShell(value) {
        return "'" + String(value).replace(
            /'/g,
            "'\"'\"'"
        ) + "'";
    }

    function configureExisting(values) {
        const hostname = values.hostname.trim();
        const ip = values.ip.trim();
        const user = values.user.trim();
        const remote = `${user}@${ip}`;

        setCommand(
            "sshExistingInstallKey",
            "sudo -u himp env " +
            "HOME=/var/lib/himp " +
            "ssh-copy-id " +
            "-o StrictHostKeyChecking=accept-new " +
            "-i /var/lib/himp/.ssh/id_ed25519.pub " +
            remote
        );

        setCommand(
            "sshExistingTest",
            "sudo -u himp env " +
            "HOME=/var/lib/himp " +
            "ssh " +
            "-o BatchMode=yes " +
            "-o PasswordAuthentication=no " +
            "-o IdentitiesOnly=yes " +
            "-i /var/lib/himp/.ssh/id_ed25519 " +
            remote +
            " " +
            quoteShell("id && hostname -f")
        );

        if (values.become) {
            existingBecomeStep.classList.remove(
                "d-none"
            );

            setCommand(
                "sshExistingBecomeTest",
                "sudo -u himp env " +
                "HOME=/var/lib/himp " +
                "ssh " +
                "-o BatchMode=yes " +
                "-o PasswordAuthentication=no " +
                "-o IdentitiesOnly=yes " +
                "-i /var/lib/himp/.ssh/id_ed25519 " +
                remote +
                " " +
                quoteShell("sudo -n id")
            );

            setCommand(
                "sshExistingAnsibleTest",
                "sudo -u himp env " +
                "HOME=/var/lib/himp " +
                "PATH=/opt/himp/.venv/bin:/usr/local/bin:/usr/bin:/bin " +
                "ANSIBLE_PRIVATE_KEY_FILE=/var/lib/himp/.ssh/id_ed25519 " +
                "/usr/bin/ansible all " +
                "-i " + quoteShell(ip + ",") + " " +
                "-u " + quoteShell(user) + " " +
                "-b " +
                "-m ansible.builtin.command " +
                "-a " + quoteShell("id -u")
            );
        } else {
            existingBecomeStep.classList.add(
                "d-none"
            );

            setCommand(
                "sshExistingAnsibleTest",
                "sudo -u himp env " +
                "HOME=/var/lib/himp " +
                "PATH=/opt/himp/.venv/bin:/usr/local/bin:/usr/bin:/bin " +
                "ANSIBLE_PRIVATE_KEY_FILE=/var/lib/himp/.ssh/id_ed25519 " +
                "/usr/bin/ansible all " +
                "-i " + quoteShell(ip + ",") + " " +
                "-u " + quoteShell(user) + " " +
                "-m ansible.builtin.ping"
            );
        }

        finalUser.textContent = user;
        finalBecome.textContent =
            values.become ? "Enabled" : "Disabled";

        host.textContent =
            `${hostname} (${remote})`;
    }

    function configureDedicated(values) {
        const hostname = values.hostname.trim();
        const ip = values.ip.trim();
        const bootstrapUser = values.user.trim();

        setCommand(
            "sshDedicatedStageKey",
            "sudo -u himp env " +
            "HOME=/var/lib/himp " +
            "scp " +
            "-o StrictHostKeyChecking=accept-new " +
            "-o PreferredAuthentications=password " +
            "-o PubkeyAuthentication=no " +
            "/var/lib/himp/.ssh/id_ed25519.pub " +
            `${bootstrapUser}@${ip}:` +
            "/tmp/himp_id_ed25519.pub"
        );

        setCommand(
            "sshDedicatedTargetSetup",
            "getent passwd himp-automation >/dev/null || " +
            "useradd --create-home " +
            "--home-dir /home/himp-automation " +
            "--shell /bin/bash " +
            "--comment " +
            quoteShell("HIMP unattended automation") +
            " himp-automation; " +
            "passwd -l himp-automation; " +
            "install -d " +
            "-o himp-automation " +
            "-g himp-automation " +
            "-m 0700 " +
            "/home/himp-automation/.ssh; " +
            "install " +
            "-o himp-automation " +
            "-g himp-automation " +
            "-m 0600 " +
            "/tmp/himp_id_ed25519.pub " +
            "/home/himp-automation/.ssh/authorized_keys; " +
            "rm -f /tmp/himp_id_ed25519.pub; " +
            "printf '%s\\n' " +
            quoteShell(
                "himp-automation ALL=(ALL:ALL) NOPASSWD: ALL"
            ) +
            " > /etc/sudoers.d/himp-automation; " +
            "chown root:root /etc/sudoers.d/himp-automation; " +
            "chmod 0440 /etc/sudoers.d/himp-automation; " +
            "visudo -cf /etc/sudoers.d/himp-automation"
        );

        const remote = `himp-automation@${ip}`;

        setCommand(
            "sshDedicatedTest",
            "sudo -u himp env " +
            "HOME=/var/lib/himp " +
            "ssh " +
            "-o StrictHostKeyChecking=accept-new " +
            "-o BatchMode=yes " +
            "-o PasswordAuthentication=no " +
            "-o IdentitiesOnly=yes " +
            "-i /var/lib/himp/.ssh/id_ed25519 " +
            remote +
            " " +
            quoteShell("id && hostname -f")
        );

        setCommand(
            "sshDedicatedBecomeTest",
            "sudo -u himp env " +
            "HOME=/var/lib/himp " +
            "ssh " +
            "-o BatchMode=yes " +
            "-o PasswordAuthentication=no " +
            "-o IdentitiesOnly=yes " +
            "-i /var/lib/himp/.ssh/id_ed25519 " +
            remote +
            " " +
            quoteShell("sudo -n id")
        );

        setCommand(
            "sshDedicatedAnsibleTest",
            "sudo -u himp env " +
            "HOME=/var/lib/himp " +
            "PATH=/opt/himp/.venv/bin:/usr/local/bin:/usr/bin:/bin " +
            "ANSIBLE_PRIVATE_KEY_FILE=/var/lib/himp/.ssh/id_ed25519 " +
            "/usr/bin/ansible all " +
            "-i " + quoteShell(ip + ",") + " " +
            "-u himp-automation " +
            "-b " +
            "-m ansible.builtin.command " +
            "-a " + quoteShell("id -u")
        );

        finalUser.textContent =
            "himp-automation";

        finalBecome.textContent =
            "Enabled";

        host.textContent =
            `${hostname} (${bootstrapUser}@${ip})`;
    }

    function configure(values) {
        currentValues = {
            hostname: values.hostname || "",
            ip: values.ip || "",
            user: values.user || "",
            become: Boolean(values.become),
        };

        configureExisting(currentValues);
        updateMode();
        clearStatus();
    }

    function updateMode() {
        const dedicated = dedicatedMode.checked;

        existingPanel.classList.toggle(
            "d-none",
            dedicated
        );

        dedicatedPanel.classList.toggle(
            "d-none",
            !dedicated
        );

        if (dedicated) {
            configureDedicated(currentValues);
        } else {
            configureExisting(currentValues);
        }
    }

    function getAddHostValues() {
        return {
            hostname:
                document.getElementById(
                    "addHostHostname"
                ).value,

            ip:
                document.getElementById(
                    "addHostIp"
                ).value,

            user:
                document.getElementById(
                    "addHostUser"
                ).value,

            become:
                document.getElementById(
                    "addHostBecome"
                ).checked,
        };
    }

    function getEditHostValues() {
        return {
            hostname:
                document.getElementById(
                    "editHostHostname"
                ).value,

            ip:
                document.getElementById(
                    "editHostIp"
                ).value,

            user:
                document.getElementById(
                    "editHostUser"
                ).value,

            become:
                document.getElementById(
                    "editHostBecome"
                ).checked,
        };
    }

    function showSetup(values, source) {
        if (
            !values.hostname.trim() ||
            !values.ip.trim() ||
            !values.user.trim()
        ) {
            showStatus(
                "Enter hostname, IP address, and the current administrative or Ansible user before opening SSH Setup."
            );
            return;
        }

        currentSource = source;

        existingMode.checked = true;
        dedicatedMode.checked = false;

        configure(values);

        const form = document.getElementById(`${source}HostModal`);
        const formModal = bootstrap.Modal.getOrCreateInstance(form);
        const setupModal = bootstrap.Modal.getOrCreateInstance(modal);
        form.addEventListener("hidden.bs.modal", () => setupModal.show(), {once: true});
        modal.addEventListener("hidden.bs.modal", () => {
            form.dataset.returningFromSshSetup = "true";
            formModal.show();
            delete form.dataset.returningFromSshSetup;
        }, {once: true});
        formModal.hide();
    }

    async function copyToClipboard(
        element,
        label
    ) {
        if (!element) {
            return;
        }

        try {
            await navigator.clipboard.writeText(
                element.value
            );

            showStatus(
                `${label} copied to clipboard.`
            );
        } catch (error) {
            element.focus();
            element.select();

            showStatus(
                "Clipboard access was unavailable. The command is selected for manual copy."
            );
        }
    }

    document.querySelectorAll(
        "[data-ssh-copy-target]"
    ).forEach((button) => {
        button.addEventListener(
            "click",
            () => {
                const target =
                    document.getElementById(
                        button.dataset.sshCopyTarget
                    );

                copyToClipboard(
                    target,
                    button.dataset.sshCopyLabel ||
                    "Command"
                );
            }
        );
    });

    existingMode.addEventListener(
        "change",
        updateMode
    );

    dedicatedMode.addEventListener(
        "change",
        updateMode
    );

    const addButton = document.getElementById(
        "showAddHostSshSetupButton"
    );

    if (addButton) {
        addButton.addEventListener(
            "click",
            () => showSetup(
                getAddHostValues(),
                "add"
            )
        );
    }

    const editButton = document.getElementById(
        "showEditHostSshSetupButton"
    );

    if (editButton) {
        editButton.addEventListener(
            "click",
            () => showSetup(
                getEditHostValues(),
                "edit"
            )
        );
    }

    const applyDedicated =
        document.getElementById(
            "sshSetupApplyDedicated"
        );

    if (applyDedicated) {
        applyDedicated.addEventListener(
            "click",
            () => {
                if (currentSource === "add") {
                    document.getElementById(
                        "addHostUser"
                    ).value =
                        "himp-automation";

                    document.getElementById(
                        "addHostBecome"
                    ).checked = true;
                } else {
                    document.getElementById(
                        "editHostUser"
                    ).value =
                        "himp-automation";

                    document.getElementById(
                        "editHostBecome"
                    ).checked = true;
                }

                document.getElementById(`${currentSource}HostSshSettingsStatus`).textContent =
                    "Recommended settings applied. Verify and save to use the dedicated account.";
                bootstrap.Modal.getOrCreateInstance(modal).hide();
            }
        );
    }
});

/*
 * HIMP Inventory Group Selector
 */

document.addEventListener("DOMContentLoaded", () => {
    const addGroup = document.getElementById(
        "addHostGroup"
    );

    const editGroup = document.getElementById(
        "editHostGroup"
    );

    if (!addGroup && !editGroup) {
        return;
    }

    async function loadGroups() {
        const selects = [
            addGroup,
            editGroup,
        ].filter(Boolean);

        try {
            const response = await fetch(
                "/api/inventory/groups"
            );

            const result = await response.json();

            if (!response.ok) {
                throw new Error(
                    result.detail ||
                    `HTTP ${response.status}`
                );
            }

            const groups = result.groups || [];

            selects.forEach((select) => {
                const currentValue = select.value;

                select.replaceChildren();

                const placeholder =
                    document.createElement("option");

                placeholder.value = "";
                placeholder.textContent =
                    "Select a group";

                select.appendChild(placeholder);

                groups.forEach((group) => {
                    const option =
                        document.createElement("option");

                    option.value = group.name;
                    option.textContent =
                        `${group.name} (${group.hosts})`;

                    select.appendChild(option);
                });

                if (
                    currentValue &&
                    groups.some(
                        (group) =>
                            group.name === currentValue
                    )
                ) {
                    select.value = currentValue;
                }
            });
        } catch (err) {
            console.error(
                "Unable to load inventory groups:",
                err
            );

            selects.forEach((select) => {
                select.replaceChildren();

                const option =
                    document.createElement("option");

                option.value = "";
                option.textContent =
                    "Unable to load groups";

                select.appendChild(option);
            });
        }
    }

    if (addGroup) {
        const addModal =
            document.getElementById(
                "addHostModal"
            );

        if (addModal) {
            addModal.addEventListener(
                "show.bs.modal",
                loadGroups
            );
        }
    }

    if (editGroup) {
        const editModal =
            document.getElementById(
                "editHostModal"
            );

        if (editModal) {
            editModal.addEventListener(
                "show.bs.modal",
                loadGroups
            );
        }
    }

    loadGroups();
});

/*
 * HIMP Inventory Host Add UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const modal = document.getElementById("addHostModal");

    if (!modal) {
        return;
    }

    const hostname = document.getElementById("addHostHostname");
    const group = document.getElementById("addHostGroup");
    const ip = document.getElementById("addHostIp");
    const user = document.getElementById("addHostUser");
    const become = document.getElementById("addHostBecome");
    const saveButton = document.getElementById("saveAddHostButton");
    const pendingButton = document.getElementById("savePendingAddHostButton");
    const error = document.getElementById("addHostError");

    function clearError() {
        error.textContent = "";
        error.classList.add("d-none");
    }

    function showError(message) {
        error.textContent = message;
        error.classList.remove("d-none");
    }

    modal.addEventListener("show.bs.modal", () => {
        if (modal.dataset.returningFromSshSetup === "true") return;
        document.getElementById("addHostSshSettingsStatus").textContent = "";
        clearError();

        hostname.value = "";
        group.value = "";
        ip.value = "";
        user.value = "";
        become.checked = false;

        saveButton.disabled = false;
        saveButton.classList.remove("btn-success");
        saveButton.classList.add("btn-primary");
        saveButton.textContent = "Verify and Add Host";
    });

    async function saveHost(event) {
        const savePending = event.currentTarget === pendingButton;
        clearError();

        if (
            !hostname.value.trim() ||
            !group.value.trim() ||
            !ip.value.trim() ||
            !user.value.trim()
        ) {
            showError(
                "Hostname, group, IP address, and Ansible user are required."
            );
            return;
        }

        const payload = {
            hostname: hostname.value.trim(),
            group: group.value.trim(),
            ip: ip.value.trim(),
            user: user.value.trim(),
            become: become.checked,
            readiness: savePending ? "pending" : "verify",
        };

        const originalText = saveButton.textContent;

        saveButton.disabled = true;
        if (pendingButton) pendingButton.disabled = true;
        saveButton.textContent = savePending ? "Saving…" : "Verifying…";

        try {
            const response = await fetch(
                "/api/inventory/hosts",
                {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                    },
                    body: JSON.stringify(payload),
                }
            );

            const result = await response.json();

            if (!response.ok) {
                throw new Error(
                    result.detail?.error ||
                    result.detail ||
                    `HTTP ${response.status}`
                );
            }

            saveButton.classList.remove("btn-primary");
            saveButton.classList.add("btn-success");
            saveButton.textContent = "Added";

            setTimeout(() => {
                window.location.reload();
            }, 800);
        } catch (err) {
            console.error(err);

            showError(err.message);

            saveButton.disabled = false;
            if (pendingButton) pendingButton.disabled = false;
            saveButton.textContent = originalText;
        }
    }
    saveButton.addEventListener("click", saveHost);
    pendingButton?.addEventListener("click", saveHost);
});

/*
 * HIMP Inventory Host Remove / Restore UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const removeModal = document.getElementById(
        "removeHostModal"
    );

    const restoreModal = document.getElementById(
        "restoreHostModal"
    );

    if (!removeModal && !restoreModal) {
        return;
    }

    function showError(element, message) {
        element.textContent = message;
        element.classList.remove("d-none");
    }

    function clearError(element) {
        element.textContent = "";
        element.classList.add("d-none");
    }

    if (removeModal) {
        const removeName = document.getElementById(
            "removeHostName"
        );

        const removeButton = document.getElementById(
            "confirmRemoveHostButton"
        );

        const removeError = document.getElementById(
            "removeHostError"
        );

        let hostname = "";

        removeModal.addEventListener(
            "show.bs.modal",
            (event) => {
                clearError(removeError);

                const button = event.relatedTarget;

                if (!button) {
                    return;
                }

                hostname =
                    button.dataset.hostname || "";

                removeName.textContent = hostname;

                removeButton.disabled = false;
                removeButton.textContent =
                    "Remove Host";
            }
        );

        removeButton.addEventListener(
            "click",
            async () => {
                clearError(removeError);

                if (!hostname) {
                    showError(
                        removeError,
                        "No host was selected."
                    );
                    return;
                }

                removeButton.disabled = true;
                removeButton.textContent =
                    "Removing...";

                try {
                    const response = await fetch(
                        `/api/inventory/hosts/${encodeURIComponent(
                            hostname
                        )}`,
                        {
                            method: "DELETE",
                        }
                    );

                    const result =
                        await response.json();

                    if (!response.ok) {
                        throw new Error(
                            result.detail?.error ||
                            result.detail ||
                            `HTTP ${response.status}`
                        );
                    }

                    removeButton.classList.remove(
                        "btn-danger"
                    );

                    removeButton.classList.add(
                        "btn-success"
                    );

                    removeButton.textContent =
                        "Removed";

                    setTimeout(() => {
                        window.location.reload();
                    }, 800);
                } catch (err) {
                    console.error(err);

                    showError(
                        removeError,
                        err.message
                    );

                    removeButton.disabled = false;
                    removeButton.textContent =
                        "Remove Host";
                }
            }
        );
    }

    if (restoreModal) {
        const restoreName = document.getElementById(
            "restoreHostName"
        );

        const restoreButton = document.getElementById(
            "confirmRestoreHostButton"
        );

        const restoreError = document.getElementById(
            "restoreHostError"
        );

        let hostname = "";

        restoreModal.addEventListener(
            "show.bs.modal",
            (event) => {
                clearError(restoreError);

                const button = event.relatedTarget;

                if (!button) {
                    return;
                }

                hostname =
                    button.dataset.hostname || "";

                restoreName.textContent = hostname;

                restoreButton.disabled = false;
                restoreButton.textContent =
                    "Restore Host";
            }
        );

        restoreButton.addEventListener(
            "click",
            async () => {
                clearError(restoreError);

                if (!hostname) {
                    showError(
                        restoreError,
                        "No host was selected."
                    );
                    return;
                }

                restoreButton.disabled = true;
                restoreButton.textContent =
                    "Restoring...";

                try {
                    const response = await fetch(
                        `/api/inventory/hosts/${encodeURIComponent(
                            hostname
                        )}/restore`,
                        {
                            method: "POST",
                        }
                    );

                    const result =
                        await response.json();

                    if (!response.ok) {
                        throw new Error(
                            result.detail?.error ||
                            result.detail ||
                            `HTTP ${response.status}`
                        );
                    }

                    restoreButton.classList.remove(
                        "btn-success"
                    );

                    restoreButton.classList.add(
                        "btn-primary"
                    );

                    restoreButton.textContent =
                        "Restored";

                    setTimeout(() => {
                        window.location.reload();
                    }, 800);
                } catch (err) {
                    console.error(err);

                    showError(
                        restoreError,
                        err.message
                    );

                    restoreButton.disabled = false;
                    restoreButton.textContent =
                        "Restore Host";
                }
            }
        );
    }
});

/*
 * HIMP Inventory Host Edit UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const modal = document.getElementById("editHostModal");

    if (!modal) {
        return;
    }

    const hostname = document.getElementById(
        "editHostHostname"
    );
    const group = document.getElementById(
        "editHostGroup"
    );
    const ip = document.getElementById(
        "editHostIp"
    );
    const user = document.getElementById(
        "editHostUser"
    );
    const become = document.getElementById(
        "editHostBecome"
    );
    const saveButton = document.getElementById(
        "saveEditHostButton"
    );
    const pendingButton = document.getElementById("savePendingEditHostButton");
    const error = document.getElementById(
        "editHostError"
    );

    function clearError() {
        error.textContent = "";
        error.classList.add("d-none");
    }

    function showError(message) {
        error.textContent = message;
        error.classList.remove("d-none");
    }

    modal.addEventListener(
        "show.bs.modal",
        (event) => {
            clearError();

            const button = event.relatedTarget;

            if (!button) {
                return;
            }

            document.getElementById("editHostSshSettingsStatus").textContent = "";
            hostname.value = button.dataset.hostname || "";
            group.value = button.dataset.group || "";
            ip.value = button.dataset.ip || "";
            user.value = button.dataset.user || "";
            become.checked =
                button.dataset.become === "true";

            document.getElementById(
                "editHostModalLabel"
            ).textContent =
                `Edit Host — ${hostname.value}`;
        }
    );

    async function saveHost(event) {
        const savePending = event.currentTarget === pendingButton;
        clearError();

        if (
            !group.value.trim() ||
            !ip.value.trim() ||
            !user.value.trim()
        ) {
            showError(
                "Group, IP address, and Ansible user are required."
            );
            return;
        }

        const payload = {
            group: group.value.trim(),
            ip: ip.value.trim(),
            user: user.value.trim(),
            become: become.checked,
            readiness: savePending ? "pending" : "verify",
        };

        const originalText =
            saveButton.textContent;

        saveButton.disabled = true;
        if (pendingButton) pendingButton.disabled = true;
        saveButton.textContent = savePending ? "Saving…" : "Verifying…";

        try {
            const response = await fetch(
                `/api/inventory/hosts/${encodeURIComponent(
                    hostname.value
                )}`,
                {
                    method: "PUT",
                    headers: {
                        "Content-Type":
                            "application/json",
                    },
                    body: JSON.stringify(payload),
                }
            );

            const result = await response.json();

            if (!response.ok) {
                throw new Error(
                    result.detail?.error ||
                    result.detail ||
                    `HTTP ${response.status}`
                );
            }

            saveButton.classList.remove(
                "btn-primary"
            );
            saveButton.classList.add(
                "btn-success"
            );
            saveButton.textContent =
                "Saved";

            setTimeout(() => {
                window.location.reload();
            }, 800);

        } catch (err) {
            console.error(err);

            showError(err.message);

            saveButton.disabled = false;
            if (pendingButton) pendingButton.disabled = false;
            saveButton.textContent =
                originalText;
        }
    }
    saveButton.addEventListener("click", saveHost);
    pendingButton?.addEventListener("click", saveHost);
});


/*
 * HIMP Scheduler UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const modal = document.getElementById("scheduleModal");

    if (!modal) {
        return;
    }

    const taskId = document.getElementById("scheduleTaskId");
    const enabled = document.getElementById("scheduleEnabled");
    const frequency = document.getElementById("scheduleFrequency");
    const scheduleTime = document.getElementById("scheduleTime");
    const scheduleDay = document.getElementById("scheduleDay");
    const scheduleDayOfMonth = document.getElementById(
        "scheduleDayOfMonth"
    );
    const timeGroup = document.getElementById("scheduleTimeGroup");
    const dayGroup = document.getElementById("scheduleDayGroup");
    const dayOfMonthGroup = document.getElementById(
        "scheduleDayOfMonthGroup"
    );
    const saveButton = document.getElementById("saveScheduleButton");
    const error = document.getElementById("scheduleError");

    function updateScheduleFields() {
        const value = frequency.value;

        timeGroup.classList.toggle(
            "d-none",
            value === "manual" || value.startsWith("every_")
        );

        dayGroup.classList.toggle(
            "d-none",
            value !== "weekly"
        );

        dayOfMonthGroup.classList.toggle(
            "d-none",
            value !== "monthly"
        );
    }

    function showError(message) {
        error.textContent = message;
        error.classList.remove("d-none");
    }

    function clearError() {
        error.textContent = "";
        error.classList.add("d-none");
    }

    modal.addEventListener("show.bs.modal", async (event) => {
        clearError();

        const button = event.relatedTarget;

        if (!button) {
            return;
        }

        const id = button.dataset.taskId;
        const name = button.dataset.taskName;

        taskId.value = id;
        document.getElementById("scheduleModalLabel").textContent =
            `Edit Schedule — ${name}`;

        saveButton.disabled = true;

        try {
            const response = await fetch(
                `/api/scheduler/${encodeURIComponent(id)}`
            );

            const data = await response.json();

            if (!response.ok) {
                throw new Error(
                    data.detail || "Unable to load schedule."
                );
            }

            enabled.value = data.enabled ? "true" : "false";
            frequency.value = data.frequency;
            scheduleTime.value = data.schedule_time || "";
            scheduleDay.value =
                data.day_of_week !== null
                    ? String(data.day_of_week)
                    : "0";

            scheduleDayOfMonth.value =
                data.day_of_month !== null
                    ? String(data.day_of_month)
                    : "";

            updateScheduleFields();
        } catch (err) {
            showError(err.message);
        } finally {
            saveButton.disabled = false;
        }
    });

    frequency.addEventListener(
        "change",
        updateScheduleFields
    );

    saveButton.addEventListener("click", async () => {
        clearError();

        const selectedFrequency = frequency.value;

        const payload = {
            enabled: enabled.value === "true",
            frequency: selectedFrequency,
            schedule_time:
                selectedFrequency === "manual" || selectedFrequency.startsWith("every_")
                    ? null
                    : scheduleTime.value,
            day_of_week:
                selectedFrequency === "weekly"
                    ? Number(scheduleDay.value)
                    : null,

            day_of_month:
                selectedFrequency === "monthly"
                    ? Number(scheduleDayOfMonth.value)
                    : null,
        };

        saveButton.disabled = true;

        try {
            const response = await fetch(
                `/api/scheduler/${encodeURIComponent(taskId.value)}`,
                {
                    method: "PUT",
                    headers: {
                        "Content-Type": "application/json",
                    },
                    body: JSON.stringify(payload),
                }
            );

            const data = await response.json();

            if (!response.ok) {
                throw new Error(
                    data.detail?.error ||
                    data.detail ||
                    "Unable to update schedule."
                );
            }

            window.location.reload();
        } catch (err) {
            showError(err.message);
            saveButton.disabled = false;
        }
    });

    updateScheduleFields();
});

/*
 * HIMP Historical Activity Presentation
 */

document.addEventListener("DOMContentLoaded", () => {
    const relativeTimeElements = document.querySelectorAll(
        ".activity-relative-time"
    );

    const runtimeElements = document.querySelectorAll(
        ".activity-runtime"
    );

    const exactTimeElements = document.querySelectorAll(
        ".activity-exact-time"
    );

    const normalizeTimestamp = value => {
        if (!value) {
            return null;
        }

        let normalized = String(value).trim();

        if (
            !normalized.endsWith("Z") &&
            !/[+-]\\d{2}:?\\d{2}$/.test(normalized)
        ) {
            normalized = normalized.replace(" ", "T") + "Z";
        }

        const parsed = new Date(normalized);

        if (Number.isNaN(parsed.getTime())) {
            return null;
        }

        return parsed;
    };

    const formatRelativeTime = timestamp => {
        const elapsedSeconds = Math.max(
            Math.floor(
                (Date.now() - timestamp.getTime()) / 1000
            ),
            0
        );

        if (elapsedSeconds < 60) {
            return "just now";
        }

        const minutes = Math.floor(
            elapsedSeconds / 60
        );

        if (minutes < 60) {
            return `${minutes}m ago`;
        }

        const hours = Math.floor(
            minutes / 60
        );

        if (hours < 24) {
            return `${hours}h ago`;
        }

        const days = Math.floor(
            hours / 24
        );

        if (days < 30) {
            return `${days}d ago`;
        }

        return timestamp.toLocaleDateString();
    };

    const formatRuntime = value => {
        const seconds = Number(value);

        if (!Number.isFinite(seconds)) {
            return value;
        }

        if (seconds < 1) {
            return `${seconds.toFixed(3)} sec`;
        }

        if (seconds < 60) {
            return `${seconds.toFixed(2)} sec`;
        }

        const totalSeconds = Math.floor(seconds);
        const hours = Math.floor(
            totalSeconds / 3600
        );
        const minutes = Math.floor(
            (totalSeconds % 3600) / 60
        );
        const remainingSeconds =
            totalSeconds % 60;

        if (hours > 0) {
            return (
                `${hours}h ` +
                `${String(minutes).padStart(2, "0")}m ` +
                `${String(remainingSeconds).padStart(2, "0")}s`
            );
        }

        return (
            `${minutes}m ` +
            `${String(remainingSeconds).padStart(2, "0")}s`
        );
    };

    relativeTimeElements.forEach(element => {
        const timestamp = normalizeTimestamp(
            element.dataset.timestamp
        );

        if (!timestamp) {
            return;
        }

        element.textContent = formatRelativeTime(
            timestamp
        );
    });

    exactTimeElements.forEach(element => {
        const timestamp = normalizeTimestamp(
            element.dataset.timestamp
        );

        if (!timestamp) {
            return;
        }

        element.textContent = timestamp.toLocaleString();
    });

    runtimeElements.forEach(element => {
        element.textContent = formatRuntime(
            element.dataset.elapsed
        );
    });
});


/*
 * HIMP Automation Active Execution Status
 */

document.addEventListener("DOMContentLoaded", () => {
    const statusElements = document.querySelectorAll(
        ".automation-current-status"
    );

    if (statusElements.length === 0) {
        return;
    }

    const formatElapsed = seconds => {
        const totalSeconds = Math.max(
            Math.floor(Number(seconds) || 0),
            0
        );

        const hours = Math.floor(
            totalSeconds / 3600
        );

        const minutes = Math.floor(
            (totalSeconds % 3600) / 60
        );

        const remainingSeconds =
            totalSeconds % 60;

        if (hours > 0) {
            return (
                `${hours}h ` +
                `${String(minutes).padStart(2, "0")}m ` +
                `${String(remainingSeconds).padStart(2, "0")}s`
            );
        }

        if (minutes > 0) {
            return (
                `${minutes}m ` +
                `${String(remainingSeconds).padStart(2, "0")}s`
            );
        }

        return `${remainingSeconds}s`;
    };

    const updateHostProgress = async element => {
        const panel = element.querySelector(
            ".automation-host-progress"
        );

        if (!panel) {
            return;
        }

        const taskId = element.dataset.taskId;

        try {
            const response = await fetch(
                `/api/automation/${encodeURIComponent(taskId)}/progress`,
                {
                    headers: {
                        "Accept": "application/json"
                    },
                    cache: "no-store"
                }
            );

            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }

            const result = await response.json();

            if (!result.active || !result.progress) {
                panel.hidden = true;
                return;
            }

            const progress = result.progress;
            const hosts = Object.values(
                progress.host_results || {}
            );

            const completed = hosts.filter(host =>
                ["succeeded", "failed", "unreachable", "skipped"]
                    .includes(host.status)
            ).length;

            const total = hosts.length;

            const percent = total > 0
                ? Math.round((completed / total) * 100)
                : 0;

            panel.hidden = false;

            const summary = panel.querySelector(
                ".automation-progress-summary"
            );

            summary.textContent =
                `${completed} of ${total} hosts completed` +
                ` — Attempt ${progress.attempt}`;

            const bar = panel.querySelector(
                ".automation-progress-bar"
            );

            bar.style.width = `${percent}%`;
            bar.setAttribute(
                "aria-valuenow",
                String(percent)
            );

            const hostContainer = panel.querySelector(
                ".automation-progress-hosts"
            );

            hostContainer.replaceChildren();

            hosts.sort((a, b) =>
                String(a.host).localeCompare(String(b.host))
            );

            for (const host of hosts) {
                const row = document.createElement("div");
                row.className = "mb-1";

                const name = document.createElement("strong");
                name.textContent = String(host.host || "Unknown");

                const status = document.createElement("span");
                status.className = "ms-2";
                status.textContent = String(
                    host.status || "pending"
                );

                row.append(name, status);

                if (host.last_task) {
                    const task = document.createElement("div");
                    task.className = "text-secondary";
                    task.textContent = String(host.last_task);
                    row.append(task);
                }

                hostContainer.append(row);
            }

        } catch (error) {
            console.error(
                `Unable to load host progress for ${taskId}:`,
                error
            );

            // Do not present stale progress as current.
            panel.hidden = true;
        }
    };

    const updateTaskStatus = async element => {
        const taskId = element.dataset.taskId;

        const badge = element.querySelector(
            ".automation-current-badge"
        );

        const started = element.querySelector(
            ".automation-current-started"
        );

        const elapsed = element.querySelector(
            ".automation-current-elapsed"
        );

        const runButton = document.querySelector(
            `.automation-run-button[data-task-id="${CSS.escape(taskId)}"]`
        );

        try {
            const response = await fetch(
                `/api/automation/${encodeURIComponent(taskId)}/status`,
                {
                    headers: {
                        "Accept": "application/json"
                    }
                }
            );

            const result = await response.json();

            if (!response.ok) {
                throw new Error(
                    result.detail ||
                    `HTTP ${response.status}`
                );
            }

            if (result.running) {
                badge.className =
                    "badge bg-warning text-dark automation-current-badge";
                badge.textContent = "Running";

                started.textContent =
                    result.started_at
                        ? `Started — ${result.started_at}`
                        : "";

                elapsed.textContent =
                    result.elapsed_seconds !== null
                        ? `Elapsed — ${formatElapsed(result.elapsed_seconds)}`
                        : "";

                if (runButton) {
                    runButton.disabled = true;

                    if (
                        runButton.textContent.trim() === "Run Now"
                    ) {
                        runButton.textContent = "Running...";
                    }
                }

                return;
            }

            badge.className =
                "badge bg-secondary automation-current-badge";
            badge.textContent = "Idle";
            started.textContent = "";
            elapsed.textContent = "";

            if (runButton) {
                runButton.disabled = false;

                if (
                    runButton.textContent.trim() === "Running..."
                ) {
                    runButton.textContent = "Run Now";
                }
            }

        } catch (error) {
            console.error(
                `Unable to load automation status for ${taskId}:`,
                error
            );

            badge.className =
                "badge bg-secondary automation-current-badge";
            badge.textContent = "Unknown";
            started.textContent = "";
            elapsed.textContent = "";
        }
    };

    const refreshStatuses = () => {
        statusElements.forEach(element => {
            updateTaskStatus(element);
            updateHostProgress(element);
        });
    };

    refreshStatuses();

    window.setInterval(
        refreshStatuses,
        5000
    );
});


/*
 * HIMP Automation Run UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const buttons = document.querySelectorAll(
        ".automation-run-button"
    );

    buttons.forEach(button => {
        button.addEventListener("click", async () => {
            const taskId = button.dataset.taskId;
            const originalText = button.textContent;

            const confirmed = confirm(
                `Run automation "${taskId}" now?`
            );

            if (!confirmed) {
                return;
            }

            button.disabled = true;
            button.classList.remove(
                "btn-outline-success",
                "btn-success",
                "btn-danger"
            );
            button.classList.add("btn-warning", "text-dark");
            button.textContent = "Running...";

            try {
                const response = await fetch(
                      `/api/automation/${encodeURIComponent(taskId)}/run`,
                      {
                          method: "POST",
                          headers: {
                              "Content-Type": "application/json"
                          },
                          body: JSON.stringify({
                              confirmed: true
                          })
                      }
                  );

                  const result = await response.json();

                if (!response.ok) {
                    throw new Error(
                        result.detail ||
                        `HTTP ${response.status}`
                    );
                }

                button.classList.remove(
                    "btn-warning",
                    "text-dark"
                );
                button.classList.add("btn-success");
                button.textContent = "Completed";

                setTimeout(() => {
                    button.disabled = false;
                    button.classList.remove("btn-success");
                    button.classList.add("btn-outline-success");
                    button.textContent = originalText;
                }, 3000);

            } catch (error) {
                console.error(error);

                button.disabled = false;
                button.classList.remove(
                    "btn-warning",
                    "text-dark"
                );
                button.classList.add("btn-danger");
                button.textContent = "Failed";

                setTimeout(() => {
                    button.classList.remove("btn-danger");
                    button.classList.add("btn-outline-success");
                    button.textContent = originalText;
                }, 3000);
            }
        });
    });
});

/*
 * HIMP Execution History Detail UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const modal = document.getElementById(
        "executionDetailsModal"
    );

    if (!modal) {
        return;
    }

    const loading = document.getElementById(
        "executionDetailsLoading"
    );

    const content = document.getElementById(
        "executionDetailsContent"
    );

    const error = document.getElementById(
        "executionDetailsError"
    );

    const executionId = document.getElementById(
        "executionDetailsId"
    );

    const plugin = document.getElementById(
        "executionDetailsPlugin"
    );

    const status = document.getElementById(
        "executionDetailsStatus"
    );

    const returnCode = document.getElementById(
        "executionDetailsReturnCode"
    );

    const elapsed = document.getElementById(
        "executionDetailsElapsed"
    );

    const executedAt = document.getElementById(
        "executionDetailsExecutedAt"
    );

    const stdout = document.getElementById(
        "executionDetailsStdout"
    );

    const stderr = document.getElementById(
        "executionDetailsStderr"
    );

    const warnings = document.getElementById(
        "executionDetailsWarnings"
    );

    const artifacts = document.getElementById(
        "executionDetailsArtifacts"
    );

    const reset = () => {
        loading.classList.remove("d-none");
        content.classList.add("d-none");
        error.classList.add("d-none");
        error.textContent = "";

        executionId.textContent = "";
        plugin.textContent = "";
        status.textContent = "";
        returnCode.textContent = "";
        elapsed.textContent = "";
        executedAt.textContent = "";

        stdout.textContent = "";
        stderr.textContent = "";
        warnings.textContent = "";
        artifacts.textContent = "";
    };

    const formatJson = (value) => {
        try {
            return JSON.stringify(
                value,
                null,
                2
            );
        } catch {
            return String(value);
        }
    };

    const loadExecution = async (id) => {
        reset();

        try {
            const response = await fetch(
                `/api/executions/id/${encodeURIComponent(id)}`
            );

            const result = await response.json();

            if (!response.ok) {
                throw new Error(
                    result.detail ||
                    "Unable to load execution details."
                );
            }

            executionId.textContent = result.id;
            plugin.textContent = result.plugin;

            status.innerHTML = result.success
                ? '<span class="badge bg-success">Success</span>'
                : '<span class="badge bg-danger">Failed</span>';

            returnCode.textContent =
                result.return_code;

            elapsed.textContent =
                `${Number(result.elapsed).toFixed(3)} sec`;

            executedAt.textContent =
                result.executed_at;

            stdout.textContent =
                result.stdout || "(none)";

            stderr.textContent =
                result.stderr || "(none)";

            warnings.textContent =
                result.warnings &&
                result.warnings.length
                    ? formatJson(result.warnings)
                    : "(none)";

            artifacts.textContent =
                result.artifacts &&
                result.artifacts.length
                    ? formatJson(result.artifacts)
                    : "(none)";

            loading.classList.add("d-none");
            content.classList.remove("d-none");

        } catch (loadError) {
            loading.classList.add("d-none");
            error.textContent =
                loadError.message ||
                "Unable to load execution details.";
            error.classList.remove("d-none");
        }
    };

    document.querySelectorAll(
        ".execution-details-button"
    ).forEach((button) => {
        button.addEventListener(
            "click",
            () => {
                loadExecution(
                    button.dataset.executionId
                );
            }
        );
    });
});

/*
 * HIMP Inventory SSH Connectivity Test UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const modal = document.getElementById(
        "sshTestModal"
    );

    if (!modal) {
        return;
    }

    const loading = document.getElementById(
        "sshTestLoading"
    );

    const error = document.getElementById(
        "sshTestError"
    );

    const result = document.getElementById(
        "sshTestResult"
    );

    const host = document.getElementById(
        "sshTestHost"
    );

    const address = document.getElementById(
        "sshTestAddress"
    );

    const user = document.getElementById(
        "sshTestUser"
    );

    const status = document.getElementById(
        "sshTestStatus"
    );

    const elapsed = document.getElementById(
        "sshTestElapsed"
    );

    const message = document.getElementById(
        "sshTestMessage"
    );

    const stderrContainer = document.getElementById(
        "sshTestStderrContainer"
    );

    const stderr = document.getElementById(
        "sshTestStderr"
    );

    const reset = () => {
        loading.classList.remove("d-none");
        error.classList.add("d-none");
        result.classList.add("d-none");

        error.textContent = "";

        host.textContent = "";
        address.textContent = "";
        user.textContent = "";
        status.textContent = "";
        elapsed.textContent = "";
        message.textContent = "";

        stderr.textContent = "";
        stderrContainer.classList.add("d-none");
    };

    const statusBadge = (value, success) => {
        const badge = document.createElement("span");

        badge.className = success
            ? "badge bg-success"
            : "badge bg-danger";

        badge.textContent = value;

        return badge;
    };

    const testHost = async (
        hostname,
        button
    ) => {
        reset();

        button.disabled = true;

        const originalText = button.textContent;

        button.textContent = "Testing...";

        const bootstrapModal =
            bootstrap.Modal.getOrCreateInstance(
                modal
            );

        bootstrapModal.show();

        try {
            const response = await fetch(
                `/api/inventory/hosts/${encodeURIComponent(hostname)}/ssh-test`,
                {
                    method: "POST",
                }
            );

            const data = await response.json();

            if (!response.ok) {
                throw new Error(
                    data.detail?.error ||
                    data.detail ||
                    "Unable to test SSH connectivity."
                );
            }

            host.textContent =
                data.hostname;

            address.textContent =
                data.ip;

            user.textContent =
                data.user;

            status.replaceChildren(
                statusBadge(
                    data.status,
                    data.success
                )
            );

            elapsed.textContent =
                `${Number(data.elapsed).toFixed(3)} sec`;

            message.textContent =
                data.message ||
                "No additional information.";

            if (data.stderr) {
                stderr.textContent =
                    data.stderr;

                stderrContainer.classList.remove(
                    "d-none"
                );
            }

            loading.classList.add("d-none");
            result.classList.remove("d-none");

        } catch (testError) {
            loading.classList.add("d-none");

            error.textContent =
                testError.message ||
                "Unable to test SSH connectivity.";

            error.classList.remove("d-none");

        } finally {
            button.disabled = false;
            button.textContent = originalText;
        }
    };

    document.querySelectorAll(
        ".test-ssh-button"
    ).forEach((button) => {
        button.addEventListener(
            "click",
            () => {
                testHost(
                    button.dataset.hostname,
                    button
                );
            }
        );
    });
});

/*
 * HIMP Inventory Host Health UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const modal = document.getElementById(
        "hostHealthModal"
    );

    if (!modal) {
        return;
    }

    const loading = document.getElementById(
        "hostHealthLoading"
    );

    const error = document.getElementById(
        "hostHealthError"
    );

    const result = document.getElementById(
        "hostHealthResult"
    );

    const host = document.getElementById(
        "hostHealthHost"
    );

    const check = document.getElementById(
        "hostHealthCheck"
    );

    const status = document.getElementById(
        "hostHealthStatus"
    );

    const elapsed = document.getElementById(
        "hostHealthElapsed"
    );

    const sshStatus = document.getElementById(
        "hostHealthSSHStatus"
    );

    const returnCode = document.getElementById(
        "hostHealthReturnCode"
    );

    const message = document.getElementById(
        "hostHealthMessage"
    );

    const stdout = document.getElementById(
        "hostHealthStdout"
    );

    const stderr = document.getElementById(
        "hostHealthStderr"
    );

    const stdoutContainer = document.getElementById(
        "hostHealthStdoutContainer"
    );

    const stderrContainer = document.getElementById(
        "hostHealthStderrContainer"
    );

    const reset = () => {
        loading.classList.remove("d-none");
        error.classList.add("d-none");
        result.classList.add("d-none");

        error.textContent = "";

        host.textContent = "";
        check.textContent = "";
        status.textContent = "";
        elapsed.textContent = "";
        sshStatus.textContent = "";
        returnCode.textContent = "";
        message.textContent = "";

        stdout.textContent = "";
        stderr.textContent = "";

        stdoutContainer.classList.add("d-none");
        stderrContainer.classList.add("d-none");
    };

    const showResult = (data) => {
        const healthResult = (
            data.results &&
            data.results.length
        )
            ? data.results[0]
            : null;

        if (!healthResult) {
            throw new Error(
                "Host health response contained no results."
            );
        }

        const details = healthResult.details || {};

        host.textContent = data.hostname || "(unknown)";
        check.textContent = healthResult.check || "(unknown)";

        status.textContent =
            healthResult.status || "UNKNOWN";

        status.classList.remove(
            "text-success",
            "text-warning",
            "text-danger",
            "text-secondary"
        );

        if (healthResult.status === "PASS") {
            status.classList.add("text-success");
        } else if (
            healthResult.status === "WARNING"
        ) {
            status.classList.add("text-warning");
        } else if (
            healthResult.status === "FAIL"
        ) {
            status.classList.add("text-danger");
        } else {
            status.classList.add("text-secondary");
        }

        elapsed.textContent =
            `${Number(
                healthResult.duration_ms || 0
            ).toFixed(3)} ms`;

        sshStatus.textContent =
            details.ssh_status || "(none)";

        returnCode.textContent =
            details.return_code ?? "(none)";

        message.textContent =
            healthResult.message || "(none)";

        if (details.stdout) {
            stdout.textContent = details.stdout;
            stdoutContainer.classList.remove(
                "d-none"
            );
        }

        if (details.stderr) {
            stderr.textContent = details.stderr;
            stderrContainer.classList.remove(
                "d-none"
            );
        }

        loading.classList.add("d-none");
        result.classList.remove("d-none");
    };

    const testHealth = async (
        button,
        hostname
    ) => {
        reset();

        button.disabled = true;
        const originalText = button.textContent;
        button.textContent = "Checking...";

        const bootstrapModal =
            bootstrap.Modal.getOrCreateInstance(
                modal
            );

        bootstrapModal.show();

        try {
            const response = await fetch(
                `/api/inventory/hosts/${encodeURIComponent(hostname)}/health`,
                {
                    method: "POST",
                    headers: {
                        "Accept": "application/json",
                    },
                }
            );

            const data = await response.json();

            if (!response.ok) {
                throw new Error(
                    data.detail?.error ||
                    data.detail ||
                    "Unable to check host health."
                );
            }

            showResult(data);

        } catch (healthError) {
            loading.classList.add("d-none");

            error.textContent =
                healthError.message ||
                "Unable to check host health.";

            error.classList.remove("d-none");

        } finally {
            button.disabled = false;
            button.textContent = originalText;
        }
    };

    document.querySelectorAll(
        ".host-health-button"
    ).forEach((button) => {
        button.addEventListener(
            "click",
            () => {
                testHealth(
                    button,
                    button.dataset.hostname
                );
            }
        );
    });
});

/*
 * HIMP Inventory Host Health History UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const modal = document.getElementById(
        "hostHealthHistoryModal"
    );

    if (!modal) {
        return;
    }

    const loading = document.getElementById(
        "hostHealthHistoryLoading"
    );

    const error = document.getElementById(
        "hostHealthHistoryError"
    );

    const result = document.getElementById(
        "hostHealthHistoryResult"
    );

    const host = document.getElementById(
        "hostHealthHistoryHost"
    );

    const count = document.getElementById(
        "hostHealthHistoryCount"
    );

    const rows = document.getElementById(
        "hostHealthHistoryRows"
    );

    const empty = document.getElementById(
        "hostHealthHistoryEmpty"
    );

    const reset = () => {
        loading.classList.remove("d-none");
        error.classList.add("d-none");
        result.classList.add("d-none");
        empty.classList.add("d-none");

        error.textContent = "";
        host.textContent = "";
        count.textContent = "";
        rows.innerHTML = "";
    };

    const statusClass = (status) => {
        if (status === "PASS") {
            return "text-success";
        }

        if (status === "WARNING") {
            return "text-warning";
        }

        if (status === "FAIL") {
            return "text-danger";
        }

        return "text-secondary";
    };

    const formatDetails = (details) => {
        try {
            return JSON.stringify(
                details || {},
                null,
                2
            );
        } catch {
            return String(details);
        }
    };

    const renderHistory = (data) => {
        const history = Array.isArray(data.history)
            ? data.history
            : [];

        host.textContent =
            data.hostname || "(unknown)";

        count.textContent =
            data.count ?? history.length;

        rows.innerHTML = "";

        if (history.length === 0) {
            empty.classList.remove("d-none");
            loading.classList.add("d-none");
            result.classList.remove("d-none");
            return;
        }

        history.forEach((entry) => {
            const row = document.createElement("tr");

            const id = document.createElement("td");
            id.textContent = entry.id ?? "";
            row.appendChild(id);

            const check = document.createElement("td");
            check.textContent =
                entry.check_name || "(unknown)";
            row.appendChild(check);

            const status = document.createElement("td");
            status.textContent =
                entry.status || "UNKNOWN";
            status.classList.add(
                statusClass(entry.status)
            );
            row.appendChild(status);

            const runtime = document.createElement("td");
            runtime.textContent =
                `${Number(
                    entry.duration_ms || 0
                ).toFixed(3)} ms`;
            row.appendChild(runtime);

            const message = document.createElement("td");
            message.textContent =
                entry.message || "(none)";
            row.appendChild(message);

            const executed = document.createElement("td");
            executed.textContent =
                entry.created_at || "(unknown)";
            row.appendChild(executed);

            const details = document.createElement("td");

            const detailsPre =
                document.createElement("pre");

            detailsPre.className =
                "mb-0 bg-black border border-secondary rounded p-2 text-light";

            detailsPre.style.maxWidth = "420px";
            detailsPre.style.maxHeight = "180px";
            detailsPre.style.overflow = "auto";

            detailsPre.textContent =
                formatDetails(entry.details);

            details.appendChild(detailsPre);
            row.appendChild(details);

            rows.appendChild(row);
        });

        loading.classList.add("d-none");
        result.classList.remove("d-none");
    };

    const loadHistory = async (
        button,
        hostname
    ) => {
        reset();

        button.disabled = true;

        const originalText = button.textContent;
        button.textContent = "Loading...";

        const bootstrapModal =
            bootstrap.Modal.getOrCreateInstance(
                modal
            );

        bootstrapModal.show();

        try {
            const response = await fetch(
                `/api/inventory/hosts/${encodeURIComponent(hostname)}/health/history`,
                {
                    headers: {
                        "Accept": "application/json",
                    },
                }
            );

            const data = await response.json();

            if (!response.ok) {
                throw new Error(
                    data.detail?.error ||
                    data.detail ||
                    "Unable to load host health history."
                );
            }

            renderHistory(data);

        } catch (historyError) {
            loading.classList.add("d-none");

            error.textContent =
                historyError.message ||
                "Unable to load host health history.";

            error.classList.remove("d-none");

        } finally {
            button.disabled = false;
            button.textContent = originalText;
        }
    };

    document.querySelectorAll(
        ".host-health-history-button"
    ).forEach((button) => {
        button.addEventListener(
            "click",
            () => {
                loadHistory(
                    button,
                    button.dataset.hostname
                );
            }
        );
    });
});

function initializeRemediationApprovalQueue() {

    const message = document.getElementById(
        "remediationApprovalMessage"
    );

    const groups = document.querySelectorAll(
        ".remediation-approval-actions"
    );

    if (
        !message ||
        groups.length === 0
    ) {
        return;
    }

    const showMessage = (
        text,
        success
    ) => {

        message.className = success
            ? "alert alert-success mb-3"
            : "alert alert-danger mb-3";

        message.textContent = text;
    };

    const decide = async (
        group,
        decision
    ) => {

        const approvalId =
            group.dataset.approvalId;

        const note = group.querySelector(
            ".remediation-approval-note"
        );

        const buttons =
            group.querySelectorAll("button");

        buttons.forEach(button => {
            button.disabled = true;
        });

        try {

            const response = await fetch(
                `/api/remediation/approvals/${encodeURIComponent(
                    approvalId
                )}/${decision}`,
                {
                    method: "POST",
                    headers: {
                        "Content-Type":
                            "application/json"
                    },
                    body: JSON.stringify({
                        note:
                            note.value.trim()
                            || null
                    })
                }
            );

            const result =
                await response.json();

            if (!response.ok) {
                throw new Error(
                    result.detail ||
                    `HTTP ${response.status}`
                );
            }

            showMessage(
                `Approval #${approvalId} recorded as ${result.status}.`,
                true
            );

            window.setTimeout(
                () => {
                    window.location.reload();
                },
                350
            );

        } catch (error) {

            console.error(error);

            showMessage(
                error.message,
                false
            );

            buttons.forEach(button => {
                button.disabled = false;
            });
        }
    };

    groups.forEach(group => {

        const approve =
            group.querySelector(
                ".remediation-approval-approve"
            );

        const deny =
            group.querySelector(
                ".remediation-approval-deny"
            );

        approve.addEventListener(
            "click",
            () => {
                decide(
                    group,
                    "approve"
                );
            }
        );

        deny.addEventListener(
            "click",
            () => {
                decide(
                    group,
                    "deny"
                );
            }
        );
    });
}


document.addEventListener(
    "DOMContentLoaded",
    initializeRemediationApprovalQueue
);


function initializeRemediationRun() {

    const form = document.getElementById(
        "remediationRunForm"
    );

    if (!form) {
        return;
    }

    const button = document.getElementById(
        "remediationRunButton"
    );

    const status = document.getElementById(
        "remediationRunStatus"
    );

    const resultPanel = document.getElementById(
        "remediationRunResult"
    );

    const previewPanel = document.getElementById(
        "remediationRunPreview"
    );

    const getRequest = () => ({
        source_type: document.getElementById(
            "remediationRunSourceType"
        ).value.trim(),

        source_id: document.getElementById(
            "remediationRunSourceId"
        ).value.trim(),

        baseline: document.getElementById(
            "remediationRunBaseline"
        ).value.trim() || null,

        change_limit: Number(
            document.getElementById(
                "remediationRunChangeLimit"
            ).value
        )
    });

    const generateProposals = async request => {

        const response = await fetch(
            "/api/remediation/proposals",
            {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify(request)
            }
        );

        const result = await response.json();

        if (!response.ok) {
            throw new Error(
                result.detail ||
                `HTTP ${response.status}`
            );
        }

        return result;
    };

    const resetRunState = () => {

        button.disabled = false;
        button.textContent =
            "Run Remediation";

        status.textContent =
            "Ready";

        status.className =
            "badge bg-secondary";
    };

    const renderProposalPreview = (
        result,
        onProceed
    ) => {

        previewPanel.replaceChildren();

        const panel =
            document.createElement("div");

        panel.className =
            "alert alert-info mb-0";

        const title =
            document.createElement("strong");

        title.textContent =
            "Remediation Proposal";

        panel.appendChild(title);

        const proposals =
            result.proposals || [];

        if (proposals.length === 0) {

            panel.appendChild(
                document.createTextNode(
                    " No remediation actions were proposed."
                )
            );

        } else {

            const summary =
                document.createElement("div");

            summary.className = "mt-2";

            summary.textContent =
                `${proposals.length} remediation action(s) proposed.`;

            panel.appendChild(summary);

            const list =
                document.createElement("ul");

            list.className =
                "mb-0 mt-2";

            proposals.forEach(proposal => {

                const item =
                    document.createElement("li");

                const task =
                    document.createElement("strong");

                task.textContent =
                    proposal.task_id || "Unknown task";

                item.appendChild(task);

                if (proposal.reason) {
                    item.appendChild(
                        document.createTextNode(
                            ` — ${proposal.reason}`
                        )
                    );
                }

                if (proposal.evidence) {

                    const evidence =
                        document.createElement("div");

                    evidence.className =
                        "small text-muted mt-1";

                    evidence.textContent =
                        `Evidence: ${
                            JSON.stringify(
                                proposal.evidence
                            )
                        }`;

                    item.appendChild(evidence);
                }

                list.appendChild(item);
            });

            panel.appendChild(list);

            const actions =
                document.createElement("div");

            actions.className =
                "mt-3 d-flex gap-2";

            const proceedButton =
                document.createElement("button");

            proceedButton.type = "button";
            proceedButton.className =
                "btn btn-primary btn-sm";
            proceedButton.textContent =
                "Proceed with Remediation";

            const cancelButton =
                document.createElement("button");

            cancelButton.type = "button";
            cancelButton.className =
                "btn btn-secondary btn-sm";
            cancelButton.textContent =
                "Cancel";

            proceedButton.addEventListener(
                "click",
                async () => {

                    proceedButton.disabled = true;
                    cancelButton.disabled = true;

                    proceedButton.textContent =
                        "Executing...";

                    status.textContent =
                        "Running";

                    status.className =
                        "badge bg-warning text-dark";

                    try {

                        await onProceed();

                    } catch (error) {

                        renderError(error);

                    } finally {

                        proceedButton.disabled = false;
                        cancelButton.disabled = false;

                        proceedButton.textContent =
                            "Proceed with Remediation";
                    }
                }
            );

            cancelButton.addEventListener(
                "click",
                () => {

                    previewPanel.classList.add(
                        "d-none"
                    );

                    previewPanel.replaceChildren();

                    resultPanel.classList.add(
                        "d-none"
                    );

                    resultPanel.replaceChildren();

                    resetRunState();
                }
            );

            actions.appendChild(
                proceedButton
            );

            actions.appendChild(
                cancelButton
            );

            panel.appendChild(actions);
        }

        previewPanel.appendChild(panel);
        previewPanel.classList.remove("d-none");
    };

    const renderError = error => {

        console.error(error);

        status.textContent = "Failed";
        status.className = "badge bg-danger";

        const errorAlert =
            document.createElement("div");

        errorAlert.className =
            "alert alert-danger mb-0";

        const errorTitle =
            document.createElement("strong");

        errorTitle.textContent =
            "Remediation request failed.";

        errorAlert.appendChild(errorTitle);

        errorAlert.appendChild(
            document.createTextNode(
                ` ${error.message}`
            )
        );

        resultPanel.replaceChildren(
            errorAlert
        );

        resultPanel.classList.remove(
            "d-none"
        );
    };

    const renderResult = result => {

        const executions = (result.results || [])
            .map(item => item.execution)
            .filter(Boolean);

        if (result.blocked_count > 0) {

            status.textContent = "Blocked";
            status.className =
                "badge bg-danger";

        } else {

            status.textContent = "Completed";
            status.className =
                "badge bg-success";
        }

        resultPanel.replaceChildren();

        const panel =
            document.createElement("div");

        panel.className =
            result.blocked_count > 0
                ? "alert alert-danger mb-0"
                : "alert alert-success mb-0";

        const title =
            document.createElement("strong");

        title.textContent =
            result.blocked_count > 0
                ? "Remediation blocked."
                : "Remediation completed.";

        panel.appendChild(title);

        const summary =
            document.createElement("div");

        summary.className = "mt-2";

        summary.textContent =
            `Executed: ${result.executed_count ?? 0} ` +
            `action(s). Blocked: ` +
            `${result.blocked_count ?? 0} action(s).`;

        panel.appendChild(summary);

        const auditIds = (result.audit_ids || [])
            .filter(
                auditId =>
                    auditId !== null &&
                    auditId !== undefined
            );

        if (auditIds.length > 0) {

            const auditHeading =
                document.createElement("div");

            auditHeading.className =
                "mt-3 fw-semibold";

            auditHeading.textContent =
                "Audit Records";

            panel.appendChild(auditHeading);

            const auditList =
                document.createElement("ul");

            auditList.className =
                "mb-0 mt-2";

            auditIds.forEach(auditId => {

                const item =
                    document.createElement("li");

                const link =
                    document.createElement("a");

                link.href =
                    `/remediation?audit_id=${encodeURIComponent(
                        auditId
                    )}`;

                link.textContent =
                    `Audit #${auditId}`;

                link.className =
                    "link-light";

                item.appendChild(link);
                auditList.appendChild(item);
            });

            panel.appendChild(auditList);
        }

        if (executions.length > 0) {

            const executionHeading =
                document.createElement("div");

            executionHeading.className =
                "mt-3 fw-semibold";

            executionHeading.textContent =
                "Execution Results";

            panel.appendChild(
                executionHeading
            );

            const executionList =
                document.createElement("ul");

            executionList.className =
                "mb-0 mt-2";

            executions.forEach(execution => {

                const item =
                    document.createElement("li");

                const executionId =
                    execution.id;

                const success =
                    execution.success === true;

                item.textContent =
                    `Execution ${executionId} — ` +
                    `${success ? "SUCCESS" : "FAILED"}`;

                if (
                    executionId !== null &&
                    executionId !== undefined
                ) {

                    item.appendChild(
                        document.createTextNode(" — ")
                    );

                    const link =
                        document.createElement("a");

                    link.href =
                        `/automation/executions/${encodeURIComponent(
                            executionId
                        )}`;

                    link.textContent =
                        "View execution";

                    link.className =
                        "link-light";

                    item.appendChild(link);
                }

                executionList.appendChild(item);
            });

            panel.appendChild(
                executionList
            );
        }

        resultPanel.appendChild(panel);

        resultPanel.classList.remove(
            "d-none"
        );
    };

    const submitRun = async (
        confirmed
    ) => {

        const request = getRequest();

        const response = await fetch(
            "/api/remediation/run",
            {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    ...request,
                    confirmed: confirmed
                })
            }
        );

        const result = await response.json();

        if (!response.ok) {
            throw new Error(
                result.detail ||
                `HTTP ${response.status}`
            );
        }

        const decisions = (
            result.results || []
        )
            .map(item => item.decision)
            .filter(Boolean);

        if (
            !confirmed &&
            decisions.includes("CONFIRM_REQUIRED")
        ) {

            status.textContent =
                "Confirmation Required";

            status.className =
                "badge bg-warning text-dark";

            resultPanel.replaceChildren();

            const alert =
                document.createElement("div");

            alert.className =
                "alert alert-warning mb-0";

            const title =
                document.createElement("strong");

            title.textContent =
                "Confirmation required.";

            alert.appendChild(title);

            alert.appendChild(
                document.createTextNode(
                    " The existing remediation policy requires "
                    + "explicit confirmation before the affected "
                    + "remediation can proceed."
                )
            );

            const confirmButton =
                document.createElement("button");

            confirmButton.type = "button";
            confirmButton.className =
                "btn btn-warning btn-sm mt-3";
            confirmButton.textContent =
                "Confirm and Execute";

            alert.appendChild(
                document.createElement("br")
            );

            alert.appendChild(
                confirmButton
            );

            resultPanel.appendChild(
                alert
            );

            resultPanel.classList.remove(
                "d-none"
            );

            confirmButton.addEventListener(
                "click",
                async () => {

                    confirmButton.disabled =
                        true;

                    confirmButton.textContent =
                        "Confirming...";

                    status.textContent =
                        "Executing";

                    status.className =
                        "badge bg-warning text-dark";

                    try {

                        await submitRun(
                            true
                        );

                    } catch (error) {

                        renderError(
                            error
                        );

                    } finally {

                        confirmButton.disabled =
                            false;

                        confirmButton.textContent =
                            "Confirm and Execute";
                    }
                }
            );

            return;
        }

        renderResult(
            result
        );
    };

    form.addEventListener(
        "submit",
        async event => {

            event.preventDefault();

            button.disabled = true;
            button.textContent =
                "Preparing...";

            status.textContent =
                "Preparing";

            status.className =
                "badge bg-info text-dark";

            previewPanel.classList.add(
                "d-none"
            );

            previewPanel.replaceChildren();

            resultPanel.classList.add(
                "d-none"
            );

            resultPanel.replaceChildren();

            try {

                const request =
                    getRequest();

                const proposalResult =
                    await generateProposals(
                        request
                    );

                renderProposalPreview(
                    proposalResult,
                    async () => {

                        button.disabled = true;
                        button.textContent =
                            "Running...";

                        status.textContent =
                            "Running";

                        status.className =
                            "badge bg-warning text-dark";

                        await submitRun(
                            false
                        );
                    }
                );

                button.textContent =
                    "Proposal Ready";

                status.textContent =
                    "Review Required";

                status.className =
                    "badge bg-info text-dark";

            } catch (error) {

                renderError(
                    error
                );

            } finally {

                button.disabled = false;
                button.textContent =
                    "Run Remediation";
            }
        }
    );
}

document.addEventListener(
    "DOMContentLoaded",
    initializeRemediationRun
);

/*
 * HIMP Inventory Group Edit UI
 */

document.addEventListener("DOMContentLoaded", () => {
    const modalElement =
        document.getElementById(
            "editInventoryGroupModal"
        );

    const nameInput =
        document.getElementById(
            "editInventoryGroupName"
        );

    const saveButton =
        document.getElementById(
            "saveInventoryGroup"
        );

    const errorElement =
        document.getElementById(
            "editInventoryGroupError"
        );

    if (
        !modalElement ||
        !nameInput ||
        !saveButton ||
        !errorElement
    ) {
        return;
    }

    let currentGroup = null;

    const showError = (message) => {
        errorElement.textContent = message;
        errorElement.classList.remove("d-none");
    };

    const clearError = () => {
        errorElement.textContent = "";
        errorElement.classList.add("d-none");
    };

    document
        .querySelectorAll(
            '.update-target[data-update-type="group"]'
        )
        .forEach((button) => {
            button.addEventListener(
                "click",
                () => {
                    currentGroup =
                        button.dataset.target;

                    nameInput.value =
                        currentGroup;

                    clearError();

                    bootstrap.Modal
                        .getOrCreateInstance(
                            modalElement
                        )
                        .show();

                    window.setTimeout(
                        () => {
                            nameInput.focus();
                            nameInput.select();
                        },
                        150
                    );
                }
            );
        });

    saveButton.addEventListener(
        "click",
        async () => {
            const newGroup =
                nameInput.value.trim();

            clearError();

            if (!currentGroup) {
                showError(
                    "No inventory group was selected."
                );
                return;
            }

            if (!newGroup) {
                showError(
                    "Group name cannot be empty."
                );
                return;
            }

            saveButton.disabled = true;

            try {
                const response =
                    await fetch(
                        `/api/inventory/groups/${encodeURIComponent(
                            currentGroup
                        )}`,
                        {
                            method: "PUT",
                            headers: {
                                "Content-Type":
                                    "application/json",
                            },
                            body: JSON.stringify({
                                new_group: newGroup,
                            }),
                        }
                    );

                const result =
                    await response.json();

                if (!response.ok) {
                    throw new Error(
                        result?.detail?.error ||
                        result?.detail ||
                        `HTTP ${response.status}`
                    );
                }

                bootstrap.Modal
                    .getOrCreateInstance(
                        modalElement
                    )
                    .hide();

                window.location.reload();
            } catch (error) {
                console.error(
                    "Unable to update inventory group:",
                    error
                );

                showError(
                    error.message ||
                    "Unable to update inventory group."
                );
            } finally {
                saveButton.disabled = false;
            }
        }
    );
});


/*
 * Phase 13.3 — Remediation Scheduling
 *
 * Approved remediation may be scheduled for one-time future execution.
 * Browser-local datetime input is explicitly converted to ISO UTC before
 * it reaches the API.
 */

document.addEventListener("DOMContentLoaded", () => {

    function remediationScheduleMessage(message, success) {
        const element = document.getElementById(
            "remediationScheduleMessage"
        );

        if (!element) {
            return;
        }

        element.className = success
            ? "alert alert-success mb-3"
            : "alert alert-danger mb-3";

        element.textContent = message;
    }


    document.querySelectorAll(
        ".remediation-schedule-create"
    ).forEach((button) => {

        button.addEventListener("click", async () => {

            const control = button.closest(
                ".remediation-schedule-control"
            );

            if (!control) {
                return;
            }

            const approvalId = control.dataset.approvalId;

            const input = control.querySelector(
                ".remediation-schedule-time"
            );

            if (!input || !input.value) {
                remediationScheduleMessage(
                    "Select a remediation execution date and time.",
                    false
                );
                return;
            }

            const localDate = new Date(
                input.value
            );

            if (Number.isNaN(localDate.getTime())) {
                remediationScheduleMessage(
                    "The remediation execution time is invalid.",
                    false
                );
                return;
            }

            button.disabled = true;
            button.textContent = "Scheduling...";

            try {

                const response = await fetch(
                    `/api/remediation/schedules?approval_id=${encodeURIComponent(approvalId)}`,
                    {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json"
                        },
                        body: JSON.stringify({
                            scheduled_for: localDate.toISOString()
                        })
                    }
                );

                const payload = await response.json();

                if (!response.ok) {
                    throw new Error(
                        payload.detail
                        || "Unable to schedule remediation."
                    );
                }

                remediationScheduleMessage(
                    "Remediation scheduled successfully.",
                    true
                );

                window.location.reload();

            } catch (error) {

                remediationScheduleMessage(
                    error.message,
                    false
                );

                button.disabled = false;
                button.textContent = "Schedule";
            }
        });
    });


    document.querySelectorAll(
        ".remediation-schedule-cancel"
    ).forEach((button) => {

        button.addEventListener("click", async () => {

            const scheduleId = button.dataset.scheduleId;

            const note = window.prompt(
                "Cancellation note (optional):",
                ""
            );

            if (note === null) {
                return;
            }

            button.disabled = true;
            button.textContent = "Cancelling...";

            try {

                const response = await fetch(
                    `/api/remediation/schedules/${encodeURIComponent(scheduleId)}/cancel`,
                    {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json"
                        },
                        body: JSON.stringify({
                            note: note || null
                        })
                    }
                );

                const payload = await response.json();

                if (!response.ok) {
                    throw new Error(
                        payload.detail
                        || "Unable to cancel remediation schedule."
                    );
                }

                remediationScheduleMessage(
                    "Remediation schedule cancelled.",
                    true
                );

                window.location.reload();

            } catch (error) {

                remediationScheduleMessage(
                    error.message,
                    false
                );

                button.disabled = false;
                button.textContent = "Cancel";
            }
        });
    });
});

/* -------------------------------------------------------------------------
 * Phase 16.2 Maintenance Window Controls
 * ------------------------------------------------------------------------- */

document.addEventListener(
    "DOMContentLoaded",
    () => {
        const createButton = document.getElementById(
            "createMaintenanceWindowButton"
        );

        const errorElement = document.getElementById(
            "maintenanceWindowError"
        );

        const showMaintenanceError = (message) => {
            if (!errorElement) {
                return;
            }

            errorElement.textContent = message;
            errorElement.classList.remove("d-none");
        };

        const clearMaintenanceError = () => {
            if (!errorElement) {
                return;
            }

            errorElement.textContent = "";
            errorElement.classList.add("d-none");
        };

        const parseApiError = async (response) => {
            try {
                const body = await response.json();

                if (typeof body.detail === "string") {
                    return body.detail;
                }

                if (
                    body.detail &&
                    typeof body.detail.error === "string"
                ) {
                    return body.detail.error;
                }

                if (typeof body.message === "string") {
                    return body.message;
                }
            } catch (error) {
                // Use generic HTTP error below.
            }

            return `Request failed with HTTP ${response.status}.`;
        };

        if (createButton) {
            createButton.addEventListener(
                "click",
                async () => {
                    clearMaintenanceError();

                    const name = document.getElementById(
                        "maintenanceWindowName"
                    ).value.trim();

                    const reason = document.getElementById(
                        "maintenanceWindowReason"
                    ).value.trim();

                    const taskId = document.getElementById(
                        "maintenanceWindowTaskId"
                    ).value.trim();

                    const startsValue = document.getElementById(
                        "maintenanceWindowStartsAt"
                    ).value;

                    const endsValue = document.getElementById(
                        "maintenanceWindowEndsAt"
                    ).value;

                    if (
                        !name ||
                        !reason ||
                        !startsValue ||
                        !endsValue
                    ) {
                        showMaintenanceError(
                            "Name, reason, start, and end are required."
                        );
                        return;
                    }

                    const startsAt = new Date(startsValue);
                    const endsAt = new Date(endsValue);

                    if (
                        Number.isNaN(startsAt.getTime()) ||
                        Number.isNaN(endsAt.getTime())
                    ) {
                        showMaintenanceError(
                            "Start and end must be valid dates."
                        );
                        return;
                    }

                    if (endsAt <= startsAt) {
                        showMaintenanceError(
                            "End must be later than start."
                        );
                        return;
                    }

                    createButton.disabled = true;

                    try {
                        const response = await fetch(
                            "/api/maintenance-windows",
                            {
                                method: "POST",
                                headers: {
                                    "Content-Type": "application/json",
                                },
                                body: JSON.stringify({
                                    name,
                                    reason,
                                    task_id: taskId || null,
                                    starts_at: startsAt.toISOString(),
                                    ends_at: endsAt.toISOString(),
                                    enabled: true,
                                }),
                            }
                        );

                        if (!response.ok) {
                            throw new Error(
                                await parseApiError(response)
                            );
                        }

                        window.location.reload();
                    } catch (error) {
                        showMaintenanceError(
                            error.message ||
                            "Unable to create maintenance window."
                        );
                    } finally {
                        createButton.disabled = false;
                    }
                }
            );
        }

        document.querySelectorAll(
            ".maintenance-window-toggle"
        ).forEach(
            (button) => {
                button.addEventListener(
                    "click",
                    async () => {
                        const windowId = button.dataset.windowId;

                        const currentlyEnabled = (
                            button.dataset.enabled === "true"
                        );

                        button.disabled = true;

                        try {
                            const response = await fetch(
                                `/api/maintenance-windows/${windowId}/enabled`,
                                {
                                    method: "PUT",
                                    headers: {
                                        "Content-Type": "application/json",
                                    },
                                    body: JSON.stringify({
                                        enabled: !currentlyEnabled,
                                    }),
                                }
                            );

                            if (!response.ok) {
                                throw new Error(
                                    await parseApiError(response)
                                );
                            }

                            window.location.reload();
                        } catch (error) {
                            window.alert(
                                error.message ||
                                "Unable to update maintenance window."
                            );

                            button.disabled = false;
                        }
                    }
                );
            }
        );
    }
);
