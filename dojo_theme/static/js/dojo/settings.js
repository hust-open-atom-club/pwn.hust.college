var error_template =
    '<div class="alert alert-danger alert-dismissable" role="alert">\n' +
    '  <span class="sr-only">Error:</span>\n' +
    '  <span id="message"></span>' +
    '  <button type="button" class="close" data-dismiss="alert" aria-label="Close"><span aria-hidden="true">×</span></button>\n' +
    '</div>';

var success_template =
    '<div class="alert alert-success alert-dismissable submit-row" role="alert">\n' +
    '  <strong>Success!</strong>\n' +
    '  <span id="message"></span>' +
    '  <button type="button" class="close" data-dismiss="alert" aria-label="Close"><span aria-hidden="true">×</span></button>\n' +
    '</div>';

function form_fetch_and_show(name, endpoint, method, success_message, confirm_msg=null) {
    const form = $(`#${name}-form`);
    const results = $(`#${name}-results`);
    form.submit(e => {
        e.preventDefault();
        results.empty();
        const params = form.serializeJSON();

        if (confirm_msg && !confirm(confirm_msg(form, params))) return;

        CTFd.fetch(endpoint, {
            method: method,
            credentials: "same-origin",
            headers: {
                Accept: "application/json",
                "Content-Type": "application/json"
            },
            body: JSON.stringify(params)
        }).then(response => {
            return response.json()
        }).then(result => {
            if (result.success) {
                results.html(success_template);
                results.find("#message").text(success_message);
            } else {
                results.html(error_template);
                results.find("#message").text(result.error);
                if (result.deploy_url) {
                    results.find("#message").append(
                        " ",
                        $("<a>", { href: result.deploy_url, target: "_blank", text: "open deploy key settings" })
                    );
                }
            }
        });
    });
}


function button_fetch_and_show(name, endpoint, method,data, success_message, confirm_msg=null) {
    const button = $(`#${name}-button`);
    const results = $(`#${name}-results`);
    
    button.click(()=>{
        results.empty();
        if (confirm_msg && !confirm(confirm_msg(data))) return;
        CTFd.fetch(endpoint, {
            method: method,
            credentials: "same-origin",
            headers: {
                Accept: "application/json",
                "Content-Type": "application/json"
            },
            body: JSON.stringify(data)
        }).then(response => {
            return response.json()
        }).then(result => {
            if (result.success) {
                results.html(success_template);
                results.find("#message").text(success_message);
            } else {
                results.html(error_template);
                results.find("#message").text(result.error);
            }
        });
    });
}

async function copyDojoText(text, successMessage) {
    try {
        await navigator.clipboard.writeText(text);
    } catch {
        window.prompt("无法访问剪贴板，请手动复制：", text);
        return;
    }
    window.alert(successMessage);
}

$(() => {
    form_fetch_and_show("ssh-key", "/pwncollege_api/v1/ssh_key", "POST", "Your public key has been updated");
    form_fetch_and_show("discord", "/pwncollege_api/v1/discord", "DELETE", "Your discord account has been disconnected");
    form_fetch_and_show("dojo-create", "/pwncollege_api/v1/dojo/create", "POST", "Your dojo has been created");
    form_fetch_and_show("dojo-promote-admin", `/pwncollege_api/v1/dojo/${init.dojo}/promote-admin`, "POST", "User has been promoted to admin.", confirm_msg = (form, params) => {
        var user_name = form.find(`#name-for-${params["user_id"]}`)
        return `Promote ${user_name.text()} (UID ${params["user_id"]}) to admin?`;
    });
    form_fetch_and_show("dojo-promote-dojo", `/pwncollege_api/v1/dojo/${init.dojo}/promote-dojo`, "POST", "Dojo has been made official!", confirm_msg = (form, params) => {
        return "Make this dojo official? Official dojos are accessible by their ID, without the hex differentiator, and show up in more dojo listings.";
    });
    form_fetch_and_show("dojo-award-prune", `/pwncollege_api/v1/dojo/${init.dojo}/prune-awards`, "POST", "Legacy awards have been pruned.", confirm_msg = (form, params) => {
        return `Prune all awarded emoji based on updated completion requirements?`;
    });
    button_fetch_and_show("dojo-delete",  `/dojo/${init.dojo}/delete/`, "POST", {dojo: init.dojo} ,"Dojo has been deleted.",x=> `Are you sure you want to delete the dojo "${x.dojo}"? This action cannot be undone.`);
    
    $("#dojo-invite-button").on("click", event => {
        event.preventDefault();
        const url = new URL(event.currentTarget.dataset.dojo, window.location.origin);
        copyDojoText(url.href, "链接已复制到剪贴板！");
    });

    $(".copy-button").on("click", event => {
        const input = event.currentTarget.closest(".input-group").querySelector("input[name=public_key]");
        input.select();
        copyDojoText(input.value, "部署公钥已复制到剪贴板！");
    });
});
