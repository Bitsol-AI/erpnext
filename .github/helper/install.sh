#!/bin/bash

set -e

cd ~ || exit

sudo apt update
sudo apt remove mysql-server mysql-client
sudo apt install libcups2-dev redis-server mariadb-client

pip install frappe-bench

githubbranch=${GITHUB_BASE_REF:-${GITHUB_REF##*/}}
frappeuser=${FRAPPE_USER:-"frappe"}
frappebranch=${FRAPPE_BRANCH:-$githubbranch}

# An update to a new Frappe version spans our frappe, erpnext and hrms, and each needs the others.
# Test its branches together instead of with the old versions.
update_branch() {
    case "$GITHUB_HEAD_REF" in
        chore/update-frappe-*)
            if git ls-remote --exit-code --heads "$1" "$GITHUB_HEAD_REF" > /dev/null; then
                echo "$GITHUB_HEAD_REF"
                return
            fi
            ;;
    esac
    echo "$2"
}

frappebranch=$(update_branch "https://github.com/${frappeuser}/frappe" "$frappebranch")
# Frappe's own repository has no -dev branches, only our fork does
if [ "$frappeuser" == "frappe" ]; then frappebranch=${frappebranch%"-dev"}; fi
# payments has no -hotfix or -dev branches
releasebranch=${githubbranch%"-hotfix"}
releasebranch=${releasebranch%"-dev"}

git clone "https://github.com/${frappeuser}/frappe" --branch "${frappebranch}" --depth 1
bench init --skip-assets --frappe-path ~/frappe --python "$(which python)" frappe-bench

mkdir ~/frappe-bench/sites/test_site

if [ "$DB" == "mariadb" ];then
    cp -r "${GITHUB_WORKSPACE}/.github/helper/site_config_mariadb.json" ~/frappe-bench/sites/test_site/site_config.json
else
    cp -r "${GITHUB_WORKSPACE}/.github/helper/site_config_postgres.json" ~/frappe-bench/sites/test_site/site_config.json
fi


if [ "$DB" == "mariadb" ];then
    # The MariaDB 11.8 client requires SSL by default, but the CI database server does not offer it.
    printf '[client]\nskip-ssl\n' > ~/.my.cnf

    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "SET GLOBAL character_set_server = 'utf8mb4'"
    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "SET GLOBAL collation_server = 'utf8mb4_unicode_ci'"

    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "CREATE USER 'test_frappe'@'localhost' IDENTIFIED BY 'test_frappe'"
    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "CREATE DATABASE test_frappe"
    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "GRANT ALL PRIVILEGES ON \`test_frappe\`.* TO 'test_frappe'@'localhost'"

    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "FLUSH PRIVILEGES"
fi

if [ "$DB" == "postgres" ];then
    echo "travis" | psql -h 127.0.0.1 -p 5432 -c "CREATE DATABASE test_frappe" -U postgres;
    echo "travis" | psql -h 127.0.0.1 -p 5432 -c "CREATE USER test_frappe WITH PASSWORD 'test_frappe'" -U postgres;
fi


install_whktml() {
    wget -O /tmp/wkhtmltox.deb https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6.1-2/wkhtmltox_0.12.6.1-2.jammy_amd64.deb
    sudo apt install /tmp/wkhtmltox.deb

}
install_whktml &
wkpid=$!


cd ~/frappe-bench || exit

sed -i 's/watch:/# watch:/g' Procfile
sed -i 's/schedule:/# schedule:/g' Procfile
sed -i 's/socketio:/# socketio:/g' Procfile
sed -i 's/redis_socketio:/# redis_socketio:/g' Procfile

bench get-app payments --branch "${releasebranch}"
bench get-app erpnext "${GITHUB_WORKSPACE}"
# timesheet.py imports hrms
bench get-app https://github.com/Bitsol-AI/hrms --branch "$(update_branch https://github.com/Bitsol-AI/hrms "$githubbranch")" --skip-assets

if [ "$TYPE" == "server" ]; then
    bench get-app https://github.com/Bitsol-AI/erpnext_fcm --skip-assets
    bench setup requirements --dev
    # Packages that hrms and fcm_notification import but do not declare. Listing frappe makes pip
    # keep its version pins. dropbox 11, pinned by our frappe, needs pkg_resources, which
    # setuptools 82 removed.
    bench pip install -e ./apps/frappe "setuptools<82" firebase_admin google-apps-meet
fi

wait $wkpid

bench start &>> ~/frappe-bench/bench_start.log &
CI=Yes bench build --app frappe &
bench --site test_site reinstall --yes

# Timesheet links to Employee Compliance Report, a DocType in hrms, so the tests need hrms on the site
if [ "$TYPE" == "server" ]; then
    bench --verbose --site test_site install-app fcm_notification
    bench --verbose --site test_site install-app hrms
fi
